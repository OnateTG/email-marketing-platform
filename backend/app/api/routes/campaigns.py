from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, EmailStr, field_validator
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models.entities import Campaign, CampaignStatus, Audience, SendingPool, PoolMember, SendingAccount, AccountStatus, Contact, AudienceContact, Suppression, CampaignRecipient, RecipientStatus

router=APIRouter(prefix='/campaigns')

class CampaignCreate(BaseModel):
    name:str=Field(min_length=1,max_length=200)
    audience_id:str|None=None
    sending_pool_id:str|None=None
    subject:str=''
    preview_text:str=''
    sender_name:str=''
    reply_to:EmailStr|None=None
    html_body:str=''
    text_body:str=''
    scheduled_at:datetime|None=None
    @field_validator('audience_id','sending_pool_id','reply_to','scheduled_at',mode='before')
    @classmethod
    def blank_to_none(cls,v):
        return None if isinstance(v,str) and not v.strip() else v
class CampaignPatch(BaseModel):
    name:str|None=Field(default=None,min_length=1,max_length=200)
    audience_id:str|None=None; sending_pool_id:str|None=None
    subject:str|None=None; preview_text:str|None=None; sender_name:str|None=None
    reply_to:EmailStr|None=None; html_body:str|None=None; text_body:str|None=None; scheduled_at:datetime|None=None
    @field_validator('audience_id','sending_pool_id','reply_to','scheduled_at',mode='before')
    @classmethod
    def blank_to_none(cls,v):
        return None if isinstance(v,str) and not v.strip() else v

def check_refs(db,data):
    """Reject unknown audience/pool IDs with a clear 422 instead of a database FK error."""
    if data.get('audience_id') and not db.get(Audience,data['audience_id']): raise HTTPException(422,'Audience not found')
    if data.get('sending_pool_id') and not db.get(SendingPool,data['sending_pool_id']): raise HTTPException(422,'Sending pool not found')

def dump(c):
    return {k:getattr(c,k) for k in ('id','name','status','audience_id','sending_pool_id','subject','preview_text','sender_name','reply_to','html_body','text_body','scheduled_at','created_at')}
def validate(db,c):
    errors=[]
    if not c.audience_id or not db.get(Audience,c.audience_id): errors.append('Choose an existing audience.')
    if not c.sending_pool_id or not db.get(SendingPool,c.sending_pool_id): errors.append('Choose an existing sending pool.')
    if not c.subject.strip(): errors.append('Subject is required.')
    from app.core.config import settings
    if not settings.app_secret_key: errors.append('Configure APP_SECRET_KEY to enable signed unsubscribe links.')
    if settings.app_env == 'production' and not settings.app_public_url.startswith('https://'):
        errors.append('APP_PUBLIC_URL must use HTTPS in production for unsubscribe links.')
    if not c.html_body.strip() and not c.text_body.strip(): errors.append('Email content is required.')
    if c.sending_pool_id:
        pool = db.get(SendingPool, c.sending_pool_id)
        if pool and not pool.active: errors.append('The selected sending pool is inactive.')
        members=db.scalars(select(PoolMember).where(PoolMember.pool_id==c.sending_pool_id,PoolMember.enabled.is_(True))).all()
        if not any((a:=db.get(SendingAccount,m.account_id)) and a.status==AccountStatus.CONNECTED and a.encrypted_credentials for m in members): errors.append('The selected sending pool has no connected accounts with saved credentials.')
    eligible=[]
    if c.audience_id:
        contacts=db.scalars(select(Contact).join(AudienceContact).where(
            AudienceContact.audience_id==c.audience_id,
            Contact.subscription_status=='subscribed',
            ~select(Suppression.id).where(Suppression.email==Contact.email).exists(),
        )).all()
        eligible=contacts
        if not eligible: errors.append('The selected audience has no eligible subscribed contacts.')
    return {'valid':not errors,'errors':errors,'eligible_recipients':len(eligible)}

@router.get('')
def list_campaigns(db:Session=Depends(get_db)):
    return [dump(c) for c in db.scalars(select(Campaign).order_by(Campaign.created_at.desc())).all()]
@router.post('')
def create_campaign(p:CampaignCreate,db:Session=Depends(get_db)):
    data=p.model_dump(); data['name']=p.name.strip(); check_refs(db,data); c=Campaign(**data); db.add(c); db.commit(); db.refresh(c); return dump(c)
@router.get('/{campaign_id}')
def get_campaign(campaign_id:str,db:Session=Depends(get_db)):
    c=db.get(Campaign,campaign_id)
    if not c: raise HTTPException(404,'Campaign not found')
    return dump(c)
@router.patch('/{campaign_id}')
def update_campaign(campaign_id:str,p:CampaignPatch,db:Session=Depends(get_db)):
    c=db.get(Campaign,campaign_id)
    if not c: raise HTTPException(404,'Campaign not found')
    if c.status not in {CampaignStatus.DRAFT,CampaignStatus.SCHEDULED}: raise HTTPException(409,'Only draft or scheduled campaigns can be edited')
    from app.models.entities import AutomationStep
    if db.scalar(select(AutomationStep.id).where(AutomationStep.campaign_id == c.id)):
        raise HTTPException(409, 'This campaign is used as an automation step template; edit it from the automation workflow after removing that step.')
    changes=p.model_dump(exclude_unset=True); check_refs(db,changes)
    for k,v in changes.items(): setattr(c,k,v)
    c.status=CampaignStatus.DRAFT; db.commit(); db.refresh(c); return dump(c)
@router.delete('/{campaign_id}',status_code=204)
def delete_campaign(campaign_id:str,db:Session=Depends(get_db)):
    c=db.get(Campaign,campaign_id)
    if not c: raise HTTPException(404,'Campaign not found')
    if c.status not in {CampaignStatus.DRAFT,CampaignStatus.SCHEDULED}: raise HTTPException(409,'Only draft or scheduled campaigns can be deleted')
    from app.models.entities import AutomationStep
    if db.scalar(select(AutomationStep.id).where(AutomationStep.campaign_id == c.id)):
        raise HTTPException(409, 'This campaign is used as an automation step template; remove the step first.')
    db.delete(c); db.commit()
@router.post('/{campaign_id}/validate')
def validate_campaign(campaign_id:str,db:Session=Depends(get_db)):
    c=db.get(Campaign,campaign_id)
    if not c: raise HTTPException(404,'Campaign not found')
    return validate(db,c)
@router.post('/{campaign_id}/schedule')
def schedule_campaign(campaign_id:str,db:Session=Depends(get_db)):
    c=db.get(Campaign,campaign_id)
    if not c: raise HTTPException(404,'Campaign not found')
    from app.models.entities import AutomationStep
    if db.scalar(select(AutomationStep.id).where(AutomationStep.campaign_id == c.id)):
        raise HTTPException(409, 'This campaign is reserved as an automation step template and cannot be scheduled separately.')
    result=validate(db,c)
    if not result['valid']: raise HTTPException(409,detail={'message':'Campaign is not ready','errors':result['errors']})
    if c.scheduled_at and c.scheduled_at.replace(tzinfo=c.scheduled_at.tzinfo or timezone.utc)<=datetime.now(timezone.utc): raise HTTPException(422,'Scheduled time must be in the future')
    c.status=CampaignStatus.SCHEDULED if c.scheduled_at else CampaignStatus.QUEUED
    db.commit(); db.refresh(c)
    try:
        if c.status == CampaignStatus.SCHEDULED:
            from app.workers.queue import enqueue_campaign_at
            enqueue_campaign_at(c.id, c.scheduled_at)
        else:
            from app.workers.queue import enqueue_campaign
            enqueue_campaign(c.id)
    except Exception as exc:
        c.status = CampaignStatus.DRAFT
        db.commit()
        raise HTTPException(503, detail=f"Could not queue campaign delivery: {type(exc).__name__}") from exc
    return {**dump(c),**result,'message':'Campaign queued for delivery. Start an RQ worker to process it.'}


@router.post('/{campaign_id}/pause')
def pause_campaign(campaign_id: str, db: Session = Depends(get_db)):
    c = db.get(Campaign, campaign_id)
    if not c:
        raise HTTPException(404, 'Campaign not found')
    if c.status not in {CampaignStatus.QUEUED, CampaignStatus.SENDING}:
        raise HTTPException(409, 'Only queued or sending campaigns can be paused')
    c.status = CampaignStatus.PAUSED
    db.commit()
    return dump(c)


@router.post('/{campaign_id}/resume')
def resume_campaign(campaign_id: str, db: Session = Depends(get_db)):
    c = db.get(Campaign, campaign_id)
    if not c:
        raise HTTPException(404, 'Campaign not found')
    if c.status != CampaignStatus.PAUSED:
        raise HTTPException(409, 'Only paused campaigns can be resumed')
    unresolved = db.scalar(select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.campaign_id == c.id, CampaignRecipient.status == RecipientStatus.UNKNOWN
    )) or 0
    if unresolved:
        raise HTTPException(409, detail=f'{unresolved} recipient delivery outcome(s) need resolution first')
    c.status = CampaignStatus.QUEUED
    db.commit()
    try:
        from app.workers.queue import enqueue_campaign
        enqueue_campaign(c.id)
    except Exception as exc:
        c.status = CampaignStatus.PAUSED
        db.commit()
        raise HTTPException(503, detail='Could not queue campaign resume') from exc
    return dump(c)


@router.get('/{campaign_id}/recipients')
def campaign_recipients(campaign_id: str, status: RecipientStatus | None = None,
                        limit: int = 100, offset: int = 0, db: Session = Depends(get_db)):
    c = db.get(Campaign, campaign_id)
    if not c:
        raise HTTPException(404, 'Campaign not found')
    limit = max(1, min(limit, 500))
    query = select(CampaignRecipient).where(CampaignRecipient.campaign_id == campaign_id)
    if status:
        query = query.where(CampaignRecipient.status == status)
    rows = db.scalars(query.order_by(CampaignRecipient.id).offset(max(0, offset)).limit(limit)).all()
    result = []
    for r in rows:
        contact = db.get(Contact, r.contact_id)
        result.append({
            'id': r.id, 'contact_id': r.contact_id, 'email': contact.email if contact else None,
            'status': r.status.value, 'assigned_account_id': r.assigned_account_id,
            'attempts': r.attempts, 'last_error': r.last_error,
            'provider_message_id': r.provider_message_id, 'sent_at': r.sent_at,
        })
    return result


class ResolveRecipient(BaseModel):
    action: str = Field(pattern='^(assume_sent|retry)$')


@router.post('/{campaign_id}/recipients/{recipient_id}/resolve')
def resolve_recipient(campaign_id: str, recipient_id: str, payload: ResolveRecipient,
                      db: Session = Depends(get_db)):
    c = db.get(Campaign, campaign_id)
    r = db.get(CampaignRecipient, recipient_id)
    if not c or not r or r.campaign_id != campaign_id:
        raise HTTPException(404, 'Campaign recipient not found')
    if r.status != RecipientStatus.UNKNOWN:
        raise HTTPException(409, 'Only recipients with an unknown delivery outcome can be resolved')
    if payload.action == 'assume_sent':
        r.status = RecipientStatus.SENT
        r.sent_at = datetime.now(timezone.utc)
        r.last_error = 'Manually marked sent after reviewing provider records.'
    else:
        if r.attempts >= 3:
            raise HTTPException(409, 'Recipient has reached the manual retry limit')
        r.status = RecipientStatus.PENDING
        r.last_error = 'Manually authorized retry after reviewing provider records.'
    db.commit()
    return {'id': r.id, 'status': r.status.value, 'campaign_status': c.status.value}


@router.get('/{campaign_id}/stats')
def campaign_stats(campaign_id: str, db: Session = Depends(get_db)):
    c = db.get(Campaign, campaign_id)
    if not c:
        raise HTTPException(404, 'Campaign not found')
    counts = {status.value: db.scalar(select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.campaign_id == campaign_id, CampaignRecipient.status == status
    )) or 0 for status in RecipientStatus}
    return {'campaign_id': campaign_id, 'campaign_status': c.status.value,
            'total': sum(counts.values()), 'counts': counts}

