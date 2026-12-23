from app.core.database import SessionLocal
from app.services.delivery import process_campaign
from app.workers.queue import enqueue_campaign_after, redis_connection


def process_campaign_job(campaign_id: str) -> dict:
    """RQ entry point. Each job owns and closes its database session."""
    lock = redis_connection.lock(f"doven:campaign:{campaign_id}", timeout=3500, blocking_timeout=3505)
    if not lock.acquire(blocking=True):
        return {"campaign_id": campaign_id, "status": "already_running"}
    db = SessionLocal()
    try:
        result = process_campaign(campaign_id, db)
        if result.get("status") == "sending" and result.get("remaining", 0) > 0 and result.get("unknown", 0) == 0:
            enqueue_campaign_after(campaign_id, 300)
        return result
    finally:
        db.close()
        try:
            lock.release()
        except Exception:
            pass


def process_automation_job(automation_id: str) -> dict:
    """Process due opt-in automation enrollments one message at a time."""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from app.models.entities import (Automation, AutomationStep, AutomationStatus, AutomationEnrollment,
        EnrollmentStatus, Campaign, CampaignRecipient, RecipientStatus, Contact, DeliveryEvent)
    from app.services.delivery import deliver_one
    lock = redis_connection.lock(f"doven:automation:{automation_id}", timeout=3500, blocking_timeout=1)
    if not lock.acquire(blocking=True):
        return {"automation_id": automation_id, "status": "already_running"}
    db = SessionLocal()
    sent = deferred = stopped = completed = 0
    try:
        automation = db.get(Automation, automation_id)
        if not automation or automation.status != AutomationStatus.ACTIVE:
            return {"automation_id": automation_id, "status": "inactive"}
        now = datetime.now(timezone.utc)
        rows = db.scalars(select(AutomationEnrollment).where(
            AutomationEnrollment.automation_id == automation_id,
            AutomationEnrollment.status == EnrollmentStatus.ACTIVE,
            AutomationEnrollment.next_run_at <= now).order_by(AutomationEnrollment.next_run_at).limit(100)).all()
        steps = db.scalars(select(AutomationStep).where(AutomationStep.automation_id == automation_id).order_by(AutomationStep.position)).all()
        for enrollment in rows:
            db.refresh(automation)
            if automation.status != AutomationStatus.ACTIVE:
                break
            contact = db.get(Contact, enrollment.contact_id)
            if not contact or contact.subscription_status != "subscribed":
                enrollment.status = EnrollmentStatus.STOPPED; enrollment.next_run_at = None; stopped += 1; continue
            if automation.stop_on_engagement:
                engaged = db.scalar(select(DeliveryEvent.id).where(DeliveryEvent.email == contact.email,
                    DeliveryEvent.event_type.in_(["open", "click"])).limit(1))
                if engaged:
                    enrollment.status = EnrollmentStatus.STOPPED; enrollment.next_run_at = None; stopped += 1; continue
            if enrollment.current_step >= len(steps):
                enrollment.status = EnrollmentStatus.COMPLETED; enrollment.next_run_at = None; completed += 1; continue
            step = steps[enrollment.current_step]
            campaign = db.get(Campaign, step.campaign_id)
            if not campaign:
                enrollment.status = EnrollmentStatus.FAILED; enrollment.last_error = "Step campaign template was deleted."; enrollment.next_run_at = None; continue
            key = f"automation:{automation_id}:{enrollment.id}:{step.id}"
            recipient = db.scalar(select(CampaignRecipient).where(CampaignRecipient.idempotency_key == key))
            if recipient is None:
                recipient = CampaignRecipient(campaign_id=campaign.id, contact_id=contact.id,
                    idempotency_key=key, status=RecipientStatus.PENDING)
                db.add(recipient); db.commit(); db.refresh(recipient)
            if recipient.status == RecipientStatus.SENT:
                outcome = "sent"
            elif recipient.status == RecipientStatus.PENDING:
                outcome = deliver_one(db, campaign, recipient, now)
            else:
                outcome = recipient.status.value
            if outcome == "sent":
                sent += 1; enrollment.current_step += 1
                if enrollment.current_step >= len(steps):
                    enrollment.status = EnrollmentStatus.COMPLETED; enrollment.next_run_at = None; completed += 1
                else:
                    delay = steps[enrollment.current_step].delay_minutes
                    enrollment.next_run_at = now + timedelta(minutes=delay)
                    deferred += 1
            elif outcome == "rate_limited":
                enrollment.next_run_at = now + timedelta(minutes=5); deferred += 1
            elif outcome in {"suppressed", "failed", "unknown", "bounced"}:
                enrollment.status = EnrollmentStatus.FAILED if outcome in {"unknown", "failed"} else EnrollmentStatus.STOPPED
                enrollment.last_error = f"Step {step.position + 1} delivery outcome: {outcome}"; enrollment.next_run_at = None
                stopped += 1
            else:
                enrollment.next_run_at = now + timedelta(minutes=5); deferred += 1
            db.commit()
        next_due = db.scalar(select(__import__("sqlalchemy").func.min(AutomationEnrollment.next_run_at)).where(
            AutomationEnrollment.automation_id == automation_id,
            AutomationEnrollment.status == EnrollmentStatus.ACTIVE,
            AutomationEnrollment.next_run_at.is_not(None)))
        if next_due is not None:
            delay = max(1, int((next_due.replace(tzinfo=next_due.tzinfo or timezone.utc) - datetime.now(timezone.utc)).total_seconds()))
            from app.workers.queue import enqueue_automation_due
            enqueue_automation_due(automation_id, delay)
        return {"automation_id": automation_id, "processed": len(rows), "sent": sent,
                "deferred": deferred, "stopped": stopped, "completed": completed, "next_run_at": next_due}
    finally:
        db.close()
        try:
            lock.release()
        except Exception:
            pass
