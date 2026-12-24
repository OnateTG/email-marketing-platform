"""Conservative, per-recipient campaign delivery orchestration."""
from __future__ import annotations
import re
from html import escape
import time
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, func, update
from sqlalchemy.orm import Session
from app.adapters.gmail.adapter import GmailAdapter
from app.adapters.smtp.adapter import SMTPAdapter
from app.core.config import settings
from app.core.security import make_unsubscribe_token
from app.api.routes.analytics import make_tracking_token
from app.domain.sending import OutboundMessage
from app.models.entities import (
    AccountStatus, AccountType, AudienceContact, Campaign, CampaignRecipient,
    CampaignStatus, Contact, PoolMember, RecipientStatus, SendingAccount, SendingPool, Suppression,
)
from app.services.suppression import is_suppressed


def _eligible_contacts(db: Session, campaign: Campaign):
    return db.scalars(
        select(Contact).join(AudienceContact).where(
            AudienceContact.audience_id == campaign.audience_id,
            Contact.subscription_status == "subscribed",
            ~select(Suppression.id).where(Suppression.email == Contact.email).exists(),
        ).order_by(Contact.id)
    ).all()


def prepare_recipients(db: Session, campaign: Campaign) -> int:
    """Create the recipient snapshot once, at the start of delivery."""
    if campaign.recipients_prepared_at is not None:
        return 0
    count = 0
    for contact in _eligible_contacts(db, campaign):
        key = f"{campaign.id}:{contact.id}"
        exists = db.scalar(select(CampaignRecipient.id).where(CampaignRecipient.idempotency_key == key))
        if not exists:
            db.add(CampaignRecipient(campaign_id=campaign.id, contact_id=contact.id,
                                     idempotency_key=key, status=RecipientStatus.PENDING))
            count += 1
    campaign.recipients_prepared_at = datetime.now(timezone.utc)
    db.commit()
    return count


def _account_candidates(db: Session, campaign: Campaign, now: datetime):
    pool = db.get(SendingPool, campaign.sending_pool_id) if campaign.sending_pool_id else None
    if not pool or not pool.active:
        return []
    members = db.scalars(select(PoolMember).where(
        PoolMember.pool_id == campaign.sending_pool_id, PoolMember.enabled.is_(True)
    )).all()
    candidates = []
    for member in members:
        account = db.get(SendingAccount, member.account_id)
        if not account or account.status != AccountStatus.CONNECTED or not account.encrypted_credentials:
            continue
        daily_limit = account.daily_limit or settings.default_account_daily_limit
        hourly_limit = account.hourly_limit or settings.default_account_hourly_limit
        # Reputation guardrail: reduce throughput to 25% once provider feedback crosses a threshold.
        from app.models.entities import DeliveryEvent
        sent_feedback = db.scalar(select(func.count(CampaignRecipient.id)).where(
            CampaignRecipient.assigned_account_id == account.id, CampaignRecipient.sent_at.is_not(None))) or 0
        hard = db.scalar(select(func.count(DeliveryEvent.id)).where(DeliveryEvent.account_id == account.id, DeliveryEvent.event_type == 'hard_bounce')) or 0
        soft = db.scalar(select(func.count(DeliveryEvent.id)).where(DeliveryEvent.account_id == account.id, DeliveryEvent.event_type == 'soft_bounce')) or 0
        complaints = db.scalar(select(func.count(DeliveryEvent.id)).where(DeliveryEvent.account_id == account.id, DeliveryEvent.event_type == 'complaint')) or 0
        if (hard + soft) / max(sent_feedback, 1) >= settings.reputation_bounce_threshold or complaints / max(sent_feedback, 1) >= settings.reputation_complaint_threshold:
            daily_limit = max(1, int(daily_limit * 0.25)) if daily_limit else daily_limit
            hourly_limit = max(1, int(hourly_limit * 0.25)) if hourly_limit else hourly_limit
        if daily_limit is not None:
            since = now - timedelta(days=1)
            used = db.scalar(select(func.count(CampaignRecipient.id)).where(
                CampaignRecipient.assigned_account_id == account.id,
                CampaignRecipient.sent_at.is_not(None),
                CampaignRecipient.sent_at >= since,
            )) or 0
            reserved = db.scalar(select(func.count(CampaignRecipient.id)).where(
                CampaignRecipient.assigned_account_id == account.id,
                CampaignRecipient.status.in_([RecipientStatus.SENDING, RecipientStatus.UNKNOWN]),
            )) or 0
            if used + reserved >= daily_limit:
                continue
        if hourly_limit is not None:
            since = now - timedelta(hours=1)
            used = db.scalar(select(func.count(CampaignRecipient.id)).where(
                CampaignRecipient.assigned_account_id == account.id,
                CampaignRecipient.sent_at.is_not(None),
                CampaignRecipient.sent_at >= since,
            )) or 0
            reserved = db.scalar(select(func.count(CampaignRecipient.id)).where(
                CampaignRecipient.assigned_account_id == account.id,
                CampaignRecipient.status.in_([RecipientStatus.SENDING, RecipientStatus.UNKNOWN]),
            )) or 0
            if used + reserved >= hourly_limit:
                continue
        used_total = db.scalar(select(func.count(CampaignRecipient.id)).where(
            CampaignRecipient.assigned_account_id == account.id,
            CampaignRecipient.status.in_([RecipientStatus.SENT, RecipientStatus.SENDING, RecipientStatus.UNKNOWN]),
        )) or 0
        candidates.append((used_total / max(member.weight, 1), account))
    candidates.sort(key=lambda item: (item[0], item[1].email))
    return [item[1] for item in candidates]


def _reserve_account(db: Session, campaign: Campaign, recipient: CampaignRecipient,
                     now: datetime) -> SendingAccount | None:
    """Lock and reserve an account before handing the message to a provider."""
    for candidate in _account_candidates(db, campaign, now):
        account = db.scalar(select(SendingAccount).where(
            SendingAccount.id == candidate.id
        ).with_for_update())
        if not account or account.status != AccountStatus.CONNECTED:
            db.rollback()
            continue
        allowed = True
        daily_limit = account.daily_limit or settings.default_account_daily_limit
        hourly_limit = account.hourly_limit or settings.default_account_hourly_limit
        for limit, since in ((daily_limit, now - timedelta(days=1)),
                             (hourly_limit, now - timedelta(hours=1))):
            if limit is None:
                continue
            sent = db.scalar(select(func.count(CampaignRecipient.id)).where(
                CampaignRecipient.assigned_account_id == account.id,
                CampaignRecipient.sent_at.is_not(None),
                CampaignRecipient.sent_at >= since,
            )) or 0
            reserved = db.scalar(select(func.count(CampaignRecipient.id)).where(
                CampaignRecipient.assigned_account_id == account.id,
                CampaignRecipient.status.in_([RecipientStatus.SENDING, RecipientStatus.UNKNOWN]),
            )) or 0
            if sent + reserved >= limit:
                allowed = False
                break
        if not allowed:
            db.rollback()
            continue
        recipient.assigned_account_id = account.id
        db.commit()  # release row lock only after the reservation is durable
        return account
    return None


def _adapter(account: SendingAccount):
    if account.account_type == AccountType.SMTP:
        return SMTPAdapter(account.config, account.encrypted_credentials)
    if account.account_type == AccountType.GMAIL:
        return GmailAdapter(account.encrypted_credentials)
    raise RuntimeError("Unsupported sending account type")


def _contact_values(contact: Contact) -> dict[str, str]:
    values = {"email": contact.email, "first_name": contact.first_name or "", "last_name": contact.last_name or ""}
    for key, val in (contact.attributes or {}).items():
        if re.fullmatch(r"[a-zA-Z0-9_]{1,50}", str(key)):
            values[str(key)] = str(val)
    return values


def _render(value: str, contact: Contact) -> str:
    values = _contact_values(contact)
    return re.sub(r"{{\s*([a-zA-Z0-9_]+)\s*}}", lambda m: values.get(m.group(1), ""), value)


def _render_html(value: str, contact: Contact) -> str:
    values = _contact_values(contact)
    return re.sub(r"{{\s*([a-zA-Z0-9_]+)\s*}}",
                  lambda m: escape(values.get(m.group(1), ""), quote=True), value)


def deliver_one(db: Session, campaign: Campaign, recipient: CampaignRecipient, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    # Claim via conditional UPDATE so concurrent workers cannot both send this row.
    claimed = db.execute(update(CampaignRecipient).where(
        CampaignRecipient.id == recipient.id,
        CampaignRecipient.status == RecipientStatus.PENDING,
    ).values(status=RecipientStatus.SENDING, claimed_at=now,
             attempts=CampaignRecipient.attempts + 1))
    db.commit()
    if claimed.rowcount != 1:
        return "skipped"
    recipient = db.get(CampaignRecipient, recipient.id)
    contact = db.get(Contact, recipient.contact_id)
    if not contact or contact.subscription_status != "subscribed" or is_suppressed(db, contact.email):
        recipient.status = RecipientStatus.SUPPRESSED
        recipient.claimed_at = None
        recipient.last_error = "Contact is no longer subscribed or is globally suppressed."
        db.commit()
        return "suppressed"
    account = _reserve_account(db, campaign, recipient, now)
    if not account:
        recipient.status = RecipientStatus.PENDING
        recipient.claimed_at = None
        recipient.last_error = "No connected pool account currently has available sending capacity."
        db.commit()
        return "rate_limited"
    unsubscribe_token = make_unsubscribe_token(contact.email)
    unsubscribe_url = f"{settings.app_public_url.rstrip('/')}/api/v1/unsubscribe/{unsubscribe_token}"
    html_body = _render_html(campaign.html_body, contact)
    if campaign.preview_text:
        html_body = f'<div style="display:none;max-height:0;overflow:hidden">{escape(_render(campaign.preview_text, contact))}</div>' + html_body
    tracking_base = f"{settings.app_public_url.rstrip('/')}/api/v1/analytics/track"
    # Track ordinary HTTP(S) links only; leave unsubscribe and mailto links untouched.
    html_body = re.sub(r'href=[\"\'](https?://[^\"\']+)[\"\']',
        lambda m: 'href="' + tracking_base + '/click/' + make_tracking_token(recipient.id, m.group(1)) + '"', html_body, flags=re.I)
    html_body += f'<img src="{tracking_base}/open/{make_tracking_token(recipient.id)}" width="1" height="1" alt="" style="display:none" />' 
    html_body += f'<p style="font-size:12px;color:#666">To stop receiving these emails, <a href="{unsubscribe_url}">unsubscribe</a>.</p>'
    text_body = _render(campaign.text_body, contact) if campaign.text_body else ""
    text_body += f"\n\nUnsubscribe: {unsubscribe_url}"
    message = OutboundMessage(
        delivery_id=recipient.idempotency_key,
        sender_email=account.email,
        sender_name=(campaign.sender_name or account.display_name).replace('\r', ' ').replace('\n', ' '),
        recipient_email=contact.email,
        subject=_render(campaign.subject, contact).replace('\r', ' ').replace('\n', ' '),
        html_body=html_body,
        text_body=text_body,
        headers={**({"Reply-To": campaign.reply_to} if campaign.reply_to else {}),
                 "List-Unsubscribe": f"<{unsubscribe_url}>",
                 "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"},
    )
    try:
        result = _adapter(account).send(message)
    except Exception as exc:
        # A process/provider exception after submission may have reached the recipient.
        recipient.status = RecipientStatus.UNKNOWN
        recipient.claimed_at = None
        recipient.last_error = f"Delivery outcome uncertain: {type(exc).__name__}: {str(exc)[:200]}"
        db.commit()
        return "unknown"
    if not result.accepted and result.error_code == "http_401" and account.account_type == AccountType.GMAIL:
        account.status = AccountStatus.NEEDS_REAUTH
        db.commit()
    if result.accepted:
        recipient.status = RecipientStatus.SENT
        recipient.claimed_at = None
        recipient.provider_message_id = result.provider_message_id
        recipient.sent_at = datetime.now(timezone.utc)
        recipient.last_error = None
        db.commit()
        return "sent"
    if result.transient:
        # Do not blindly retry a potentially accepted message; require operator resolution.
        recipient.status = RecipientStatus.UNKNOWN
        recipient.claimed_at = None
        recipient.last_error = f"{result.error_code or 'provider_error'}: {result.error_message or 'Provider outcome uncertain'}"
        db.commit()
        return "unknown"
    recipient.status = RecipientStatus.FAILED
    recipient.claimed_at = None
    recipient.last_error = f"{result.error_code or 'provider_error'}: {result.error_message or 'Send rejected'}"
    db.commit()
    return "failed"


def process_campaign(campaign_id: str, db: Session, *, sleep_seconds: float | None = None) -> dict:
    if sleep_seconds is None:
        sleep_seconds = settings.send_interval_seconds
    sleep_seconds = max(0.0, float(sleep_seconds))
    campaign = db.get(Campaign, campaign_id)
    if not campaign:
        return {"campaign_id": campaign_id, "status": "missing"}
    if campaign.status == CampaignStatus.SCHEDULED:
        scheduled = campaign.scheduled_at
        if scheduled and scheduled.tzinfo is None:
            scheduled = scheduled.replace(tzinfo=timezone.utc)
        if scheduled and scheduled > datetime.now(timezone.utc):
            return {"campaign_id": campaign_id, "status": "scheduled", "processed": 0}
        campaign.status = CampaignStatus.QUEUED
    if campaign.status not in {CampaignStatus.QUEUED, CampaignStatus.SENDING}:
        return {"campaign_id": campaign_id, "status": campaign.status.value, "processed": 0}
    # A prior worker may have died after claiming a row. Never blindly resend it.
    interrupted = db.scalars(select(CampaignRecipient).where(
        CampaignRecipient.campaign_id == campaign_id,
        CampaignRecipient.status == RecipientStatus.SENDING,
    )).all()
    if interrupted:
        for row in interrupted:
            row.status = RecipientStatus.UNKNOWN
            row.claimed_at = None
            row.last_error = "Worker stopped while delivery was in progress; provider outcome requires review."
        campaign.status = CampaignStatus.PAUSED
        db.commit()
        return {"campaign_id": campaign_id, "status": "paused", "processed": 0,
                "unknown": len(interrupted), "reason": "interrupted_delivery"}
    pool = db.get(SendingPool, campaign.sending_pool_id) if campaign.sending_pool_id else None
    if not pool or not pool.active:
        campaign.status = CampaignStatus.PAUSED
        db.commit()
        return {"campaign_id": campaign_id, "status": "paused", "processed": 0,
                "reason": "sending_pool_inactive"}
    campaign.status = CampaignStatus.SENDING
    db.commit()
    prepare_recipients(db, campaign)
    counts = {"sent": 0, "failed": 0, "suppressed": 0, "unknown": 0}
    processed_total = 0
    while processed_total < 100:
        campaign = db.get(Campaign, campaign_id)
        if not campaign or campaign.status != CampaignStatus.SENDING:
            break
        recipient = db.scalar(select(CampaignRecipient).where(
            CampaignRecipient.campaign_id == campaign_id,
            CampaignRecipient.status == RecipientStatus.PENDING,
        ).order_by(CampaignRecipient.id).limit(1))
        if not recipient:
            break
        result = deliver_one(db, campaign, recipient)
        processed_total += 1
        if result in counts:
            counts[result] += 1
        if result == "unknown":
            campaign.status = CampaignStatus.PAUSED
            db.commit()
            break
        if result == "rate_limited":
            current_pool = db.get(SendingPool, campaign.sending_pool_id) if campaign.sending_pool_id else None
            if not current_pool or not current_pool.active:
                campaign.status = CampaignStatus.PAUSED
                db.commit()
            break
        if sleep_seconds:
            time.sleep(sleep_seconds)
    remaining = db.scalar(select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.campaign_id == campaign_id,
        CampaignRecipient.status == RecipientStatus.PENDING,
    )) or 0
    unknown = db.scalar(select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.campaign_id == campaign_id,
        CampaignRecipient.status == RecipientStatus.UNKNOWN,
    )) or 0
    failed = db.scalar(select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.campaign_id == campaign_id,
        CampaignRecipient.status == RecipientStatus.FAILED,
    )) or 0
    campaign = db.get(Campaign, campaign_id)
    if campaign and campaign.status == CampaignStatus.SENDING and remaining == 0:
        campaign.status = CampaignStatus.COMPLETED
        db.commit()
    return {"campaign_id": campaign_id, "status": campaign.status.value if campaign else "missing",
            "processed": sum(counts.values()), "counts": counts,
            "remaining": remaining, "unknown": unknown, "failed_total": failed}
