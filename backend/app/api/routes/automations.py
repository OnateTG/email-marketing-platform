from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.config import settings
import hmac
from app.models.entities import (Automation, AutomationStep, AutomationEnrollment, AutomationStatus,
    EnrollmentStatus, Campaign, Contact, CampaignRecipient, RecipientStatus, CampaignStatus)

router = APIRouter(prefix="/automations")

class AutomationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    trigger_event: str = Field(default="manual", min_length=1, max_length=80)
    trigger_config: dict = Field(default_factory=dict)
    stop_on_engagement: bool = False

class StepCreate(BaseModel):
    position: int = Field(ge=0)
    campaign_id: str
    delay_minutes: int = Field(default=0, ge=0, le=525600)

class EnrollRequest(BaseModel):
    contact_ids: list[str] = Field(min_length=1, max_length=5000)

class EventRequest(BaseModel):
    event: str = Field(min_length=1, max_length=80)
    contact_id: str
    data: dict = Field(default_factory=dict)


def _dump(a, db):
    steps = db.scalars(select(AutomationStep).where(AutomationStep.automation_id == a.id).order_by(AutomationStep.position)).all()
    enrollments = db.scalars(select(AutomationEnrollment).where(AutomationEnrollment.automation_id == a.id)).all()
    return {"id": a.id, "name": a.name, "description": a.description, "status": a.status.value,
        "trigger_event": a.trigger_event, "trigger_config": a.trigger_config or {}, "stop_on_engagement": a.stop_on_engagement,
        "steps": [{"id": s.id, "position": s.position, "campaign_id": s.campaign_id, "delay_minutes": s.delay_minutes} for s in steps],
        "enrollments": {status.value: sum(e.status == status for e in enrollments) for status in EnrollmentStatus}}

@router.get("")
def list_automations(db: Session = Depends(get_db)):
    return [_dump(a, db) for a in db.scalars(select(Automation).order_by(Automation.created_at.desc())).all()]

@router.post("")
def create_automation(p: AutomationCreate, db: Session = Depends(get_db)):
    a = Automation(name=p.name.strip(), description=p.description, trigger_event=p.trigger_event.strip(),
                   trigger_config=p.trigger_config, stop_on_engagement=p.stop_on_engagement)
    db.add(a); db.commit(); db.refresh(a)
    return _dump(a, db)

@router.get("/eligible-contacts")
def eligible_contacts(q: str = "", limit: int = 500, db: Session = Depends(get_db)):
    from sqlalchemy import or_
    from app.models.entities import Suppression
    limit = max(1, min(limit, 1000))
    stmt = select(Contact).where(Contact.subscription_status == "subscribed",
        ~Contact.email.in_(select(Suppression.email)))
    if q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(or_(Contact.email.ilike(term), Contact.first_name.ilike(term), Contact.last_name.ilike(term)))
    rows = db.scalars(stmt.order_by(Contact.email).limit(limit)).all()
    return [{"id": c.id, "email": c.email, "name": (c.first_name + " " + c.last_name).strip()} for c in rows]

@router.get("/{automation_id}")
def get_automation(automation_id: str, db: Session = Depends(get_db)):
    a = db.get(Automation, automation_id)
    if not a: raise HTTPException(404, "Automation not found")
    return _dump(a, db)

@router.post("/{automation_id}/steps")
def add_step(automation_id: str, p: StepCreate, db: Session = Depends(get_db)):
    a = db.get(Automation, automation_id)
    c = db.get(Campaign, p.campaign_id)
    if not a or not c: raise HTTPException(404, "Automation or campaign template not found")
    if c.status != CampaignStatus.DRAFT or not c.sending_pool_id or not c.subject.strip() or not (c.html_body.strip() or c.text_body.strip()):
        raise HTTPException(409, "Step template must be a complete draft campaign with a sending pool and message content")
    if db.scalar(select(CampaignRecipient.id).where(CampaignRecipient.campaign_id == c.id)):
        raise HTTPException(409, "Campaigns with existing recipient history cannot be reused as automation templates")
    if a.status != AutomationStatus.DRAFT: raise HTTPException(409, "Pause an automation before changing its steps; only drafts can be edited")
    if db.scalar(select(AutomationStep.id).where(AutomationStep.automation_id == a.id, AutomationStep.position == p.position)):
        raise HTTPException(409, "A step already uses that position")
    if db.scalar(select(AutomationStep.id).where(AutomationStep.campaign_id == p.campaign_id)):
        raise HTTPException(409, "A campaign template can belong to only one automation step; duplicate the campaign for reuse")
    s = AutomationStep(automation_id=a.id, position=p.position, campaign_id=c.id, delay_minutes=p.delay_minutes)
    db.add(s); db.commit(); db.refresh(s)
    return {"id": s.id, "position": s.position, "campaign_id": s.campaign_id, "delay_minutes": s.delay_minutes}

@router.delete("/{automation_id}/steps/{step_id}", status_code=204)
def delete_step(automation_id: str, step_id: str, db: Session = Depends(get_db)):
    a = db.get(Automation, automation_id); s = db.get(AutomationStep, step_id)
    if not a or not s or s.automation_id != a.id: raise HTTPException(404, "Automation step not found")
    if a.status != AutomationStatus.DRAFT: raise HTTPException(409, "Only draft automation steps can be deleted")
    db.delete(s); db.commit()

@router.post("/{automation_id}/activate")
def activate(automation_id: str, db: Session = Depends(get_db)):
    a = db.get(Automation, automation_id)
    if not a: raise HTTPException(404, "Automation not found")
    steps = db.scalars(select(AutomationStep).where(AutomationStep.automation_id == a.id)).all()
    if not steps:
        raise HTTPException(409, "Add at least one step before activating")
    for step in steps:
        campaign = db.get(Campaign, step.campaign_id)
        if not campaign or campaign.status != CampaignStatus.DRAFT:
            raise HTTPException(409, "Every automation step must reference an existing draft campaign")
    a.status = AutomationStatus.ACTIVE; db.commit()
    return _dump(a, db)

@router.post("/{automation_id}/pause")
def pause(automation_id: str, db: Session = Depends(get_db)):
    a = db.get(Automation, automation_id)
    if not a: raise HTTPException(404, "Automation not found")
    a.status = AutomationStatus.PAUSED; db.commit()
    return _dump(a, db)

@router.post("/{automation_id}/resume")
def resume(automation_id: str, db: Session = Depends(get_db)):
    a = db.get(Automation, automation_id)
    if not a: raise HTTPException(404, "Automation not found")
    a.status = AutomationStatus.ACTIVE; db.commit()
    from app.workers.queue import enqueue_automation_due
    enqueue_automation_due(a.id)
    return _dump(a, db)

@router.post("/{automation_id}/enroll")
def enroll(automation_id: str, p: EnrollRequest, db: Session = Depends(get_db)):
    a = db.get(Automation, automation_id)
    if not a: raise HTTPException(404, "Automation not found")
    if a.status != AutomationStatus.ACTIVE: raise HTTPException(409, "Automation must be active to enrol contacts")
    steps = db.scalars(select(AutomationStep).where(AutomationStep.automation_id == a.id).order_by(AutomationStep.position)).all()
    if not steps: raise HTTPException(409, "Automation has no steps")
    added, skipped = 0, 0
    for cid in dict.fromkeys(p.contact_ids):
        contact = db.get(Contact, cid)
        if not contact or contact.subscription_status != "subscribed": skipped += 1; continue
        exists = db.scalar(select(AutomationEnrollment.id).where(AutomationEnrollment.automation_id == a.id, AutomationEnrollment.contact_id == cid))
        if exists: skipped += 1; continue
        db.add(AutomationEnrollment(automation_id=a.id, contact_id=cid, status=EnrollmentStatus.ACTIVE,
                                    current_step=0, next_run_at=datetime.now(timezone.utc) + timedelta(minutes=steps[0].delay_minutes)))
        added += 1
    db.commit()
    from app.workers.queue import enqueue_automation_due
    enqueue_automation_due(a.id)
    return {"automation_id": a.id, "enrolled": added, "skipped": skipped}

@router.post("/events")
def trigger_event(p: EventRequest, integration_token: str = Header(default="", alias="X-Integration-Token"), db: Session = Depends(get_db)):
    if not settings.integration_event_token:
        raise HTTPException(503, "Event integration is disabled. Set INTEGRATION_EVENT_TOKEN to enable it.")
    if not hmac.compare_digest(integration_token, settings.integration_event_token):
        raise HTTPException(401, "Valid integration token required")
    contact = db.get(Contact, p.contact_id)
    if not contact or contact.subscription_status != "subscribed": return {"matched": 0, "enrolled": 0}
    automations = db.scalars(select(Automation).where(Automation.status == AutomationStatus.ACTIVE,
        Automation.trigger_event == p.event)).all()
    matched = enrolled = 0
    for a in automations:
        config = a.trigger_config or {}
        if config.get("attribute") and contact.attributes.get(config["attribute"]) != config.get("equals"): continue
        matched += 1
        exists = db.scalar(select(AutomationEnrollment.id).where(AutomationEnrollment.automation_id == a.id,
            AutomationEnrollment.contact_id == contact.id))
        if not exists:
            first_step = db.scalar(select(AutomationStep).where(AutomationStep.automation_id == a.id).order_by(AutomationStep.position).limit(1))
            wait = first_step.delay_minutes if first_step else 0
            db.add(AutomationEnrollment(automation_id=a.id, contact_id=contact.id,
                status=EnrollmentStatus.ACTIVE, current_step=0, next_run_at=datetime.now(timezone.utc) + timedelta(minutes=wait)))
            enrolled += 1
    db.commit()
    from app.workers.queue import enqueue_automation_due
    for a in automations: enqueue_automation_due(a.id)
    return {"matched": matched, "enrolled": enrolled}

@router.get("/{automation_id}/enrollments")
def list_enrollments(automation_id: str, db: Session = Depends(get_db)):
    if not db.get(Automation, automation_id): raise HTTPException(404, "Automation not found")
    rows = db.scalars(select(AutomationEnrollment).where(AutomationEnrollment.automation_id == automation_id).order_by(AutomationEnrollment.created_at.desc())).all()
    return [{"id": e.id, "contact_id": e.contact_id, "status": e.status.value, "current_step": e.current_step,
             "next_run_at": e.next_run_at, "last_error": e.last_error} for e in rows]

@router.post("/enrollments/{enrollment_id}/stop")
def stop_enrollment(enrollment_id: str, db: Session = Depends(get_db)):
    e = db.get(AutomationEnrollment, enrollment_id)
    if not e: raise HTTPException(404, "Enrollment not found")
    e.status = EnrollmentStatus.STOPPED; e.next_run_at = None; db.commit()
    return {"id": e.id, "status": e.status.value}


class ResolveEnrollment(BaseModel):
    action: str = Field(pattern="^(assume_sent|retry)$")

@router.post("/enrollments/{enrollment_id}/resolve")
def resolve_enrollment(enrollment_id: str, p: ResolveEnrollment, db: Session = Depends(get_db)):
    e = db.get(AutomationEnrollment, enrollment_id)
    if not e: raise HTTPException(404, "Enrollment not found")
    a = db.get(Automation, e.automation_id)
    steps = db.scalars(select(AutomationStep).where(AutomationStep.automation_id == e.automation_id).order_by(AutomationStep.position)).all()
    if e.current_step >= len(steps): raise HTTPException(409, "Enrollment has no unresolved step")
    step = steps[e.current_step]
    key = f"automation:{a.id}:{e.id}:{step.id}"
    recipient = db.scalar(select(CampaignRecipient).where(CampaignRecipient.idempotency_key == key))
    if not recipient or recipient.status != RecipientStatus.UNKNOWN:
        raise HTTPException(409, "Only an uncertain delivery outcome can be resolved")
    if p.action == "assume_sent":
        recipient.status = RecipientStatus.SENT
        recipient.sent_at = datetime.now(timezone.utc)
        recipient.last_error = "Manually marked sent after checking provider records."
        e.current_step += 1
        if e.current_step >= len(steps):
            e.status = EnrollmentStatus.COMPLETED; e.next_run_at = None
        else:
            e.status = EnrollmentStatus.ACTIVE
            e.next_run_at = datetime.now(timezone.utc) + timedelta(minutes=steps[e.current_step].delay_minutes)
    else:
        if recipient.attempts >= 3: raise HTTPException(409, "Manual retry limit reached")
        recipient.status = RecipientStatus.PENDING
        recipient.last_error = "Manual retry authorized after checking provider records."
        e.status = EnrollmentStatus.ACTIVE; e.next_run_at = datetime.now(timezone.utc)
    e.last_error = None; db.commit()
    if e.status == EnrollmentStatus.ACTIVE:
        from app.workers.queue import enqueue_automation_due
        enqueue_automation_due(a.id)
    return {"enrollment_id": e.id, "status": e.status.value, "current_step": e.current_step}
