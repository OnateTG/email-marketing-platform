"""Milestone 8: conservative deliverability intelligence and campaign preflight."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models.entities import (Campaign, AudienceContact, Contact, SendingPool, PoolMember,
    SendingAccount, AccountStatus, CampaignRecipient, DeliveryEvent, Suppression, RecipientStatus)
from app.core.config import settings

router = APIRouter(prefix="/intelligence", tags=["deliverability intelligence"])

@router.get('/domains')
def domain_intelligence(days: int = 30, db: Session = Depends(get_db)):
    if not 1 <= days <= 180: raise HTTPException(400, 'days must be between 1 and 180')
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = db.execute(select(DeliveryEvent.email, DeliveryEvent.event_type).where(
        DeliveryEvent.created_at >= since, DeliveryEvent.email.is_not(None))).all()
    data = defaultdict(lambda: defaultdict(int))
    for email, kind in rows:
        domain = email.rsplit('@', 1)[-1].lower()
        if '.' in domain: data[domain][kind] += 1
    result=[]
    for domain, counts in sorted(data.items(), key=lambda x: sum(x[1].values()), reverse=True):
        delivered=counts['delivery']; bounces=counts['hard_bounce']+counts['soft_bounce']; complaints=counts['complaint']
        volume=sum(counts.values())
        result.append({'domain':domain,'events':dict(counts),'volume':volume,
            'bounce_rate':round(bounces/max(delivered+bounces,1)*100,2),
            'complaint_rate':round(complaints/max(delivered+bounces,1)*100,3),
            'health':'critical' if complaints/max(delivered+bounces,1)>=settings.reputation_complaint_threshold or bounces/max(delivered+bounces,1)>=settings.reputation_bounce_threshold else 'watch' if bounces else 'healthy'})
    return {'window_days':days,'domains':result}

@router.get('/campaigns/{campaign_id}/preflight')
def campaign_preflight(campaign_id: str, db: Session = Depends(get_db)):
    campaign=db.get(Campaign,campaign_id)
    if not campaign: raise HTTPException(404,'Campaign not found')
    checks=[]; blockers=[]; warnings=[]
    def add(code, severity, message):
        item={'code':code,'severity':severity,'message':message}; checks.append(item)
        (blockers if severity=='blocker' else warnings if severity=='warning' else []).append(item)
    if not campaign.subject.strip(): add('missing_subject','blocker','Add a subject line.')
    if not campaign.html_body.strip() and not campaign.text_body.strip(): add('empty_content','blocker','Add email content before sending.')
    if not campaign.text_body.strip(): add('missing_text_version','warning','Add a plain-text alternative for accessibility and compatibility.')
    if 'unsubscribe' not in (campaign.html_body+campaign.text_body).lower(): add('unsubscribe_visibility','warning','Confirm that the rendered email includes a clear unsubscribe link.')
    if not campaign.audience_id: add('missing_audience','blocker','Choose an audience.')
    else:
        total=db.scalar(select(func.count(Contact.id)).join(AudienceContact).where(AudienceContact.audience_id==campaign.audience_id)) or 0
        eligible=db.scalar(select(func.count(Contact.id)).join(AudienceContact).where(AudienceContact.audience_id==campaign.audience_id,Contact.subscription_status=='subscribed',~select(Suppression.id).where(Suppression.email==Contact.email).exists())) or 0
        if eligible==0: add('no_eligible_contacts','blocker','The audience has no subscribed, non-suppressed contacts.')
        if total and eligible/total<0.5: add('low_eligibility','warning',f'Only {eligible} of {total} audience contacts are currently eligible.')
        checks.append({'code':'audience_eligibility','severity':'info','message':f'{eligible} of {total} contacts are eligible to receive this campaign.'})
    pool=db.get(SendingPool,campaign.sending_pool_id) if campaign.sending_pool_id else None
    if not pool or not pool.active: add('inactive_pool','blocker','Select an active sending pool.')
    else:
        members=db.scalars(select(PoolMember).where(PoolMember.pool_id==pool.id,PoolMember.enabled.is_(True))).all()
        connected=0
        for member in members:
            account=db.get(SendingAccount,member.account_id)
            if account and account.status==AccountStatus.CONNECTED and account.encrypted_credentials: connected+=1
        if not connected: add('no_connected_accounts','blocker','The selected pool has no connected, enabled sending accounts.')
        elif connected==1: add('single_sender','warning','Only one sending account is available; delivery has no sender redundancy.')
        checks.append({'code':'sender_capacity','severity':'info','message':f'{connected} connected sending account(s) available.'})
    if campaign.status.value not in {'draft','scheduled','queued','paused'}: add('campaign_state','warning',f'Campaign is currently {campaign.status.value}.')
    return {'campaign_id':campaign.id,'ready':not blockers,'checks':checks,'blockers':blockers,'warnings':warnings,
        'recommendation':'Resolve all blockers before queueing. Send a test message and verify authentication and unsubscribe rendering.'}

@router.get('/sending-guidance')
def sending_guidance(db: Session=Depends(get_db)):
    since=datetime.now(timezone.utc)-timedelta(days=30)
    accounts=db.scalars(select(SendingAccount).order_by(SendingAccount.email)).all(); result=[]
    for account in accounts:
        sent=db.scalar(select(func.count(CampaignRecipient.id)).where(CampaignRecipient.assigned_account_id==account.id,CampaignRecipient.sent_at>=since)) or 0
        events={k:db.scalar(select(func.count(DeliveryEvent.id)).where(DeliveryEvent.account_id==account.id,DeliveryEvent.created_at>=since,DeliveryEvent.event_type==k)) or 0 for k in ('delivery','hard_bounce','soft_bounce','complaint')}
        denominator=max(events['delivery']+events['hard_bounce']+events['soft_bounce'],sent,1)
        bounce=(events['hard_bounce']+events['soft_bounce'])/denominator; complaint=events['complaint']/denominator
        factor=3 if complaint>=settings.reputation_complaint_threshold else 2 if bounce>=settings.reputation_bounce_threshold else 1.5 if bounce>=settings.reputation_bounce_threshold/2 else 1
        result.append({'account_id':account.id,'email':account.email,'sent_30d':sent,'bounce_rate':round(bounce*100,2),'complaint_rate':round(complaint*100,3),'pacing_multiplier':factor,
            'suggested_interval_seconds':round(max(settings.send_interval_seconds,settings.send_interval_seconds*factor),2),
            'guidance':'Pause and investigate provider feedback' if factor>=3 else 'Reduce volume and review list quality' if factor>=2 else 'Increase volume gradually only after sustained healthy feedback' if sent<100 else 'Maintain current conservative pace'})
    return {'window_days':30,'accounts':result}
