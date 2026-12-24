from datetime import datetime, timezone
import sys, types
# Keep unit tests independent of a running Redis service / optional worker packages.
if "redis" not in sys.modules:
    redis_stub = types.ModuleType("redis")
    class _Redis:
        @classmethod
        def from_url(cls, *a, **k): return cls()
        def lock(self, *a, **k):
            class _Lock:
                def acquire(self, blocking=True): return True
                def release(self): return None
            return _Lock()
    redis_stub.Redis = _Redis
    sys.modules["redis"] = redis_stub
if "rq" not in sys.modules:
    rq_stub = types.ModuleType("rq")
    class _Queue:
        def __init__(self, *a, **k): pass
        def enqueue(self, *a, **k): return None
        def enqueue_in(self, *a, **k): return None
        def enqueue_at(self, *a, **k): return None
    class _Retry:
        def __init__(self, *a, **k): pass
    rq_stub.Queue = _Queue; rq_stub.Retry = _Retry
    sys.modules["rq"] = rq_stub
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.core.database import Base, get_db
from app.models.entities import (Automation, AutomationStatus, AutomationEnrollment, EnrollmentStatus,
    AutomationStep, Campaign, Contact, CampaignRecipient, RecipientStatus)


def _database(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    def override_db():
        db = Session()
        try: yield db
        finally: db.close()
    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr("app.workers.queue.enqueue_automation_due", lambda *a, **k: None)
    return engine, Session


def test_automation_create_steps_activate_and_event_enrol(monkeypatch):
    engine, Session = _database(monkeypatch)
    try:
        db = Session(); contact = Contact(email="journey@example.test", subscription_status="subscribed")
        campaign = Campaign(name="Welcome step", sending_pool_id="pool-id", subject="Welcome", html_body="Hello")
        db.add_all([contact, campaign]); db.commit(); cid, campaign_id = contact.id, campaign.id; db.close()
        with TestClient(app) as client:
            created = client.post("/api/v1/automations", json={"name":"Welcome journey", "trigger_event":"contact_created"})
            assert created.status_code == 200, created.text
            aid = created.json()["id"]
            step = client.post(f"/api/v1/automations/{aid}/steps", json={"position":0,"campaign_id":campaign_id,"delay_minutes":0})
            assert step.status_code == 200, step.text
            assert client.post(f"/api/v1/automations/{aid}/activate").status_code == 200
            from app.core.config import settings
            monkeypatch.setattr(settings, "integration_event_token", "integration-test-token")
            event = client.post("/api/v1/automations/events", headers={"X-Integration-Token":"integration-test-token"}, json={"event":"contact_created","contact_id":cid})
            assert event.status_code == 200 and event.json()["enrolled"] == 1
            duplicate = client.post("/api/v1/automations/events", headers={"X-Integration-Token":"integration-test-token"}, json={"event":"contact_created","contact_id":cid})
            assert duplicate.json()["enrolled"] == 0
            assert client.get(f"/api/v1/automations/{aid}/enrollments").json()[0]["status"] == "active"
    finally:
        app.dependency_overrides.clear(); engine.dispose()


def test_worker_delivers_one_step_and_completes_enrollment(monkeypatch):
    engine, Session = _database(monkeypatch)
    try:
        db = Session(); contact = Contact(email="send@example.test", subscription_status="subscribed")
        campaign = Campaign(name="Journey template", sending_pool_id="pool", subject="Hi", html_body="Hi")
        db.add_all([contact, campaign]); db.flush()
        automation = Automation(name="One step", status=AutomationStatus.ACTIVE, trigger_event="manual")
        db.add(automation); db.flush()
        step = AutomationStep(automation_id=automation.id, position=0, campaign_id=campaign.id, delay_minutes=0)
        enrollment = AutomationEnrollment(automation_id=automation.id, contact_id=contact.id,
            status=EnrollmentStatus.ACTIVE, current_step=0, next_run_at=datetime.now(timezone.utc))
        db.add_all([step, enrollment]); db.commit(); aid = automation.id; eid = enrollment.id; db.close()
        monkeypatch.setattr("app.workers.jobs.SessionLocal", Session)
        class Lock:
            def acquire(self, blocking=True): return True
            def release(self): return None
        class Redis:
            def lock(self, *a, **k): return Lock()
        monkeypatch.setattr("app.workers.jobs.redis_connection", Redis())
        monkeypatch.setattr("app.services.delivery.deliver_one", lambda db, campaign, recipient, now: setattr(recipient, "status", RecipientStatus.SENT) or db.commit() or "sent")
        monkeypatch.setattr("app.workers.queue.enqueue_automation_due", lambda *a, **k: None)
        from app.workers.jobs import process_automation_job
        result = process_automation_job(aid)
        assert result["sent"] == 1 and result["completed"] == 1
        db = Session(); row = db.get(AutomationEnrollment, eid)
        assert row.status == EnrollmentStatus.COMPLETED
        assert db.scalar(select(CampaignRecipient.id).where(CampaignRecipient.idempotency_key.like("automation:%")))
        db.close()
    finally:
        engine.dispose()
