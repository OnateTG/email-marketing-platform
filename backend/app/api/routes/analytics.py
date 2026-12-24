from datetime import datetime, timezone
from urllib.parse import urlparse
import secrets
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import Response, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.database import get_db
from app.core.security import URLSafeTimedSerializer
from app.models.entities import (Campaign, CampaignRecipient, Contact, DeliveryEvent,
    RecipientStatus, SendingAccount, Suppression)

router = APIRouter(prefix="/analytics", tags=["delivery analytics"])

class ProviderEvent(BaseModel):
    provider: str = Field(default="generic", max_length=40)
    event_id: str = Field(min_length=1, max_length=255)
    event_type: str = Field(min_length=1, max_length=30)
    recipient_id: str | None = None
    provider_message_id: str | None = None
    email: str | None = None
    occurred_at: datetime | None = None
    url: str | None = None
    metadata: dict = Field(default_factory=dict)

class EventBatch(BaseModel):
    events: list[ProviderEvent] = Field(min_length=1, max_length=1000)

@router.post('/events/provider')
def ingest_provider_events(batch: EventBatch, x_provider_webhook_token: str | None = Header(default=None), db: Session = Depends(get_db)):
    if settings.app_env == 'production' and not settings.provider_webhook_token:
        raise HTTPException(503, 'Provider webhook authentication is not configured')
    if settings.provider_webhook_token and not secrets.compare_digest(x_provider_webhook_token or '', settings.provider_webhook_token):
        raise HTTPException(401, 'Invalid provider webhook token')
    accepted = duplicates = 0
    for item in batch.events:
        kind = item.event_type.lower().replace('-', '_')
        aliases = {'delivered':'delivery', 'delivery':'delivery', 'bounce':'hard_bounce', 'hard_bounce':'hard_bounce',
                   'soft_bounce':'soft_bounce', 'complaint':'complaint', 'spam_complaint':'complaint', 'open':'open', 'click':'click'}
        if kind not in aliases: continue
        kind = aliases[kind]
        recipient = db.get(CampaignRecipient, item.recipient_id) if item.recipient_id else None
        if not recipient and item.provider_message_id:
            recipient = db.scalar(select(CampaignRecipient).where(CampaignRecipient.provider_message_id == item.provider_message_id))
        if not recipient and item.email:
            recipient = db.scalar(select(CampaignRecipient).join(Contact).where(Contact.email == item.email.lower()).order_by(CampaignRecipient.sent_at.desc()))
        exists = db.scalar(select(DeliveryEvent.id).where(DeliveryEvent.provider == item.provider, DeliveryEvent.provider_event_id == item.event_id))
        if exists: duplicates += 1; continue
        if kind in {'delivery','hard_bounce','soft_bounce','complaint'} and not recipient: continue
        event = DeliveryEvent(provider=item.provider, provider_event_id=item.event_id, event_type=kind,
            recipient_id=recipient.id if recipient else None, campaign_id=recipient.campaign_id if recipient else None,
            account_id=recipient.assigned_account_id if recipient else None,
            email=(item.email or (db.get(Contact, recipient.contact_id).email if recipient else None)),
            target_url=item.url, metadata_json=item.metadata or {}, occurred_at=item.occurred_at or datetime.now(timezone.utc))
        db.add(event)
        if recipient and kind == 'delivery': recipient.status = RecipientStatus.DELIVERED
        elif recipient and kind in {'hard_bounce','soft_bounce'}:
            recipient.status = (RecipientStatus.PENDING if kind == 'soft_bounce' and recipient.attempts <= settings.soft_bounce_retry_limit else RecipientStatus.BOUNCED)
            recipient.last_error = kind
            if kind == 'hard_bounce' and settings.hard_bounce_suppression_enabled:
                email = event.email.lower()
                if not db.scalar(select(Suppression.id).where(Suppression.email == email, Suppression.reason == 'hard_bounce')):
                    db.add(Suppression(email=email, reason='hard_bounce', source=item.provider))
                contact = db.scalar(select(Contact).where(Contact.email == email))
                if contact: contact.subscription_status = 'suppressed'
        elif recipient and kind == 'complaint':
            recipient.status = RecipientStatus.BOUNCED
            email = event.email.lower()
            if not db.scalar(select(Suppression.id).where(Suppression.email == email, Suppression.reason == 'complaint')):
                db.add(Suppression(email=email, reason='complaint', source=item.provider))
            contact = db.scalar(select(Contact).where(Contact.email == email))
            if contact: contact.subscription_status = 'suppressed'
        db.flush(); accepted += 1
    db.commit()
    return {'accepted': accepted, 'duplicates': duplicates}

@router.get('/campaigns/{campaign_id}')
def campaign_report(campaign_id: str, db: Session = Depends(get_db)):
    campaign = db.get(Campaign, campaign_id)
    if not campaign: raise HTTPException(404, 'Campaign not found')
    total = db.scalar(select(func.count(CampaignRecipient.id)).where(CampaignRecipient.campaign_id == campaign_id)) or 0
    statuses = {s.value: db.scalar(select(func.count(CampaignRecipient.id)).where(CampaignRecipient.campaign_id == campaign_id, CampaignRecipient.status == s)) or 0 for s in RecipientStatus}
    counts = {k: db.scalar(select(func.count(DeliveryEvent.id)).where(DeliveryEvent.campaign_id == campaign_id, DeliveryEvent.event_type == k)) or 0 for k in ('delivery','hard_bounce','soft_bounce','complaint','open','click')}
    sent = statuses.get('sent',0) + statuses.get('delivered',0) + statuses.get('bounced',0)
    unique_opens = db.scalar(select(func.count(func.distinct(DeliveryEvent.recipient_id))).where(DeliveryEvent.campaign_id == campaign_id, DeliveryEvent.event_type == 'open')) or 0
    unique_clicks = db.scalar(select(func.count(func.distinct(DeliveryEvent.recipient_id))).where(DeliveryEvent.campaign_id == campaign_id, DeliveryEvent.event_type == 'click')) or 0
    rate = lambda n,d: round(n/d*100,2) if d else 0.0
    return {'campaign_id':campaign_id,'name':campaign.name,'total_recipients':total,'statuses':statuses,'events':counts,
        'delivery_rate':rate(counts['delivery'],sent),'bounce_rate':rate(counts['hard_bounce']+counts['soft_bounce'],sent),
        'complaint_rate':rate(counts['complaint'],sent),'open_rate':rate(unique_opens,counts['delivery'] or sent),
        'click_rate':rate(unique_clicks,counts['delivery'] or sent),'unique_opens':unique_opens,'unique_clicks':unique_clicks}

@router.get('/overview')
def analytics_overview(db: Session = Depends(get_db)):
    ids = db.scalars(select(Campaign.id)).all()
    reports = [campaign_report(cid, db) for cid in ids]
    return {'campaigns': reports, 'totals': {k:sum(r['events'][k] for r in reports) for k in ('delivery','hard_bounce','soft_bounce','complaint','open','click')}}

@router.get('/accounts/reputation')
def account_reputation(db: Session = Depends(get_db)):
    result=[]
    accounts=db.scalars(select(SendingAccount).order_by(SendingAccount.email)).all()
    for account in accounts:
        sent=db.scalar(select(func.count(CampaignRecipient.id)).where(CampaignRecipient.assigned_account_id==account.id, CampaignRecipient.sent_at.is_not(None))) or 0
        counts={k:db.scalar(select(func.count(DeliveryEvent.id)).where(DeliveryEvent.account_id==account.id,DeliveryEvent.event_type==k)) or 0 for k in ('delivery','hard_bounce','soft_bounce','complaint')}
        bounce=(counts['hard_bounce']+counts['soft_bounce'])/max(sent,1); complaint=counts['complaint']/max(sent,1)
        score=max(0,min(100,100 - bounce*500 - complaint*2000))
        throttled=bounce>=settings.reputation_bounce_threshold or complaint>=settings.reputation_complaint_threshold
        result.append({'account_id':account.id,'email':account.email,'sent':sent,**counts,'reputation_score':round(score,1),'throttled':throttled,
                       'effective_daily_limit':max(1,int((account.daily_limit or settings.default_account_daily_limit)*(0.25 if throttled else 1))),
                       'effective_hourly_limit':max(1,int((account.hourly_limit or settings.default_account_hourly_limit)*(0.25 if throttled else 1)))})
    return result

# Signed opaque tracking tokens prevent arbitrary recipient/event attribution.
def _tracking_serializer():
    if not settings.app_secret_key: raise HTTPException(503,'Tracking signing key is not configured')
    return URLSafeTimedSerializer(settings.app_secret_key, salt='doven-tracking')

def make_tracking_token(recipient_id: str, destination: str | None = None):
    return _tracking_serializer().dumps({'recipient_id': recipient_id, 'destination': destination})
def _recipient_from_token(token: str, db: Session):
    try: payload=_tracking_serializer().loads(token,max_age=315360000)
    except Exception: raise HTTPException(404,'Invalid tracking token')
    recipient=db.get(CampaignRecipient,payload.get('recipient_id'))
    if not recipient: raise HTTPException(404,'Tracking recipient not found')
    return recipient

def _record(db, recipient, kind, url=None):
    event_id=f'track:{kind}:{recipient.id}:{url or "pixel"}'
    if not db.scalar(select(DeliveryEvent.id).where(DeliveryEvent.provider=='tracking',DeliveryEvent.provider_event_id==event_id)):
        contact=db.get(Contact,recipient.contact_id)
        db.add(DeliveryEvent(provider='tracking',provider_event_id=event_id,event_type=kind,recipient_id=recipient.id,campaign_id=recipient.campaign_id,account_id=recipient.assigned_account_id,email=contact.email if contact else None,target_url=url));db.commit()

@router.get('/track/open/{token}')
def track_open(token: str, db: Session=Depends(get_db)):
    recipient=_recipient_from_token(token,db);_record(db,recipient,'open')
    return Response(content=b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;',media_type='image/gif',headers={'Cache-Control':'no-store'})

@router.get('/track/click/{token}')
def track_click(token: str, db: Session=Depends(get_db)):
    recipient = _recipient_from_token(token, db)
    try:
        payload = _tracking_serializer().loads(token, max_age=315360000)
    except Exception:
        raise HTTPException(404, 'Invalid tracking token')
    url = payload.get('destination')
    parsed = urlparse(url or '')
    if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(400, 'Invalid signed tracking destination')
    _record(db, recipient, 'click', url)
    return RedirectResponse(url, status_code=302)
