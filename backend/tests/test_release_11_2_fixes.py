"""Regression tests for the 11.2 hardening release.

Most of these exercise behaviour that the SQLite-without-foreign-keys test setup used to hide, so the
integrity tests below enable foreign-key enforcement the way PostgreSQL always does.
"""
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.core.config import settings
from app.core.database import Base, get_db
from app.models.entities import (
    AccountStatus, AccountType, CampaignRecipient, Contact, RecipientStatus, SendingAccount,
)


@pytest.fixture()
def fk_client(monkeypatch):
    """Test client on a SQLite database that enforces foreign keys like PostgreSQL does."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(settings, "admin_password_hash", "")  # auth disabled for these data-layer tests
    client = TestClient(app, raise_server_exceptions=False)
    client.session_factory = Session
    yield client
    app.dependency_overrides.clear()


# ---------------------------------------------------------------- campaign drafts and references
def test_blank_audience_and_pool_ids_save_as_a_draft(fk_client):
    """The UI sends '' for an unchosen audience/pool; that used to be a foreign-key 500."""
    response = fk_client.post("/api/v1/campaigns", json={
        "name": "Draft", "audience_id": "", "sending_pool_id": "", "reply_to": "", "scheduled_at": "",
        "subject": "", "html_body": "", "text_body": "",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["audience_id"] is None and body["sending_pool_id"] is None


def test_unknown_audience_or_pool_is_a_clear_422(fk_client):
    assert fk_client.post("/api/v1/campaigns", json={"name": "X", "audience_id": "nope"}).status_code == 422
    assert fk_client.post("/api/v1/campaigns", json={"name": "X", "sending_pool_id": "nope"}).status_code == 422


def test_patch_with_blank_ids_clears_them(fk_client):
    audience = fk_client.post("/api/v1/audiences", json={"name": "A"}).json()
    campaign = fk_client.post("/api/v1/campaigns", json={"name": "C", "audience_id": audience["id"]}).json()
    patched = fk_client.patch(f"/api/v1/campaigns/{campaign['id']}", json={"audience_id": ""})
    assert patched.status_code == 200 and patched.json()["audience_id"] is None


# ---------------------------------------------------------------- deleting things that are in use
def test_deleting_in_use_audience_and_pool_is_409_not_500(fk_client):
    audience = fk_client.post("/api/v1/audiences", json={"name": "A"}).json()
    pool = fk_client.post("/api/v1/pools", json={"name": "P"}).json()
    fk_client.post("/api/v1/campaigns", json={"name": "C", "audience_id": audience["id"], "sending_pool_id": pool["id"]})
    r1 = fk_client.delete(f"/api/v1/audiences/{audience['id']}")
    r2 = fk_client.delete(f"/api/v1/pools/{pool['id']}")
    assert r1.status_code == 409 and "campaign" in r1.json()["detail"]
    assert r2.status_code == 409 and "campaign" in r2.json()["detail"]


def test_unused_audience_and_pool_still_delete(fk_client):
    audience = fk_client.post("/api/v1/audiences", json={"name": "A"}).json()
    pool = fk_client.post("/api/v1/pools", json={"name": "P"}).json()
    assert fk_client.delete(f"/api/v1/audiences/{audience['id']}").status_code in (200, 204)
    assert fk_client.delete(f"/api/v1/pools/{pool['id']}").status_code in (200, 204)


def test_deleting_account_with_delivery_history_is_409(fk_client):
    audience = fk_client.post("/api/v1/audiences", json={"name": "A"}).json()
    campaign = fk_client.post("/api/v1/campaigns", json={"name": "C", "audience_id": audience["id"]}).json()
    db = fk_client.session_factory()
    account = SendingAccount(account_type=AccountType.SMTP, email="s@example.com", status=AccountStatus.CONNECTED,
                             config={}, encrypted_credentials="x")
    contact = Contact(email="r@example.net", subscription_status="subscribed")
    db.add_all([account, contact]); db.flush()
    db.add(CampaignRecipient(campaign_id=campaign["id"], contact_id=contact.id, idempotency_key="k",
                             status=RecipientStatus.SENT, assigned_account_id=account.id))
    db.commit(); account_id = account.id; db.close()
    response = fk_client.delete(f"/api/v1/accounts/{account_id}")
    assert response.status_code == 409 and "Disable" in response.json()["detail"]


# ---------------------------------------------------------------- suppressed contacts are visible
def test_suppressed_contacts_are_counted_and_filterable(fk_client):
    audience = fk_client.post("/api/v1/audiences", json={"name": "A"}).json()
    db = fk_client.session_factory()
    from app.models.entities import AudienceContact
    contact = Contact(email="bounced@example.net", subscription_status="suppressed")
    db.add(contact); db.flush(); db.add(AudienceContact(audience_id=audience["id"], contact_id=contact.id)); db.commit(); db.close()
    listed = [a for a in fk_client.get("/api/v1/audiences").json() if a["id"] == audience["id"]][0]
    assert listed["total"] == 1 and listed["suppressed"] == 1
    contacts = fk_client.get(f"/api/v1/audiences/{audience['id']}/contacts", params={"status": "suppressed"})
    assert contacts.status_code == 200


# ---------------------------------------------------------------- reports CSV safety
def test_csv_cells_that_look_like_formulas_are_neutralised():
    from app.api.routes.reports import _csv_safe
    assert _csv_safe('=HYPERLINK("http://evil","x")').startswith("'=")
    assert _csv_safe("+1+1").startswith("'+") and _csv_safe("-2").startswith("'-") and _csv_safe("@SUM(A1)").startswith("'@")
    assert _csv_safe("Black Friday") == "Black Friday" and _csv_safe(42) == 42


# ---------------------------------------------------------------- integration event token is its own secret
def test_automation_events_use_a_dedicated_token(fk_client, monkeypatch):
    payload = {"event": "signup", "contact_id": "missing"}
    monkeypatch.setattr(settings, "provider_webhook_token", "provider-secret")
    monkeypatch.setattr(settings, "integration_event_token", "")
    assert fk_client.post("/api/v1/automations/events", json=payload,
                          headers={"X-Integration-Token": "provider-secret"}).status_code == 503  # disabled, provider token not accepted
    monkeypatch.setattr(settings, "integration_event_token", "integration-secret")
    assert fk_client.post("/api/v1/automations/events", json=payload,
                          headers={"X-Integration-Token": "provider-secret"}).status_code == 401
    assert fk_client.post("/api/v1/automations/events", json=payload).status_code == 401
    ok = fk_client.post("/api/v1/automations/events", json=payload, headers={"X-Integration-Token": "integration-secret"})
    assert ok.status_code not in (401, 503)  # authorised; the unknown contact is handled by the route itself


# ---------------------------------------------------------------- sessions
class _FakeRedis:
    def __init__(self): self.store = {}
    def exists(self, key): return key in self.store
    def set(self, key, value, ex=None, nx=False):
        if nx and key in self.store: return None
        self.store[key] = value; return True


def test_logout_revokes_the_session_server_side(monkeypatch):
    import app.workers.queue as queue
    from app.core import security
    monkeypatch.setattr(settings, "app_secret_key", "k" * 40)
    monkeypatch.setattr(settings, "admin_password_hash", "pbkdf2_sha256$1$a$b")
    monkeypatch.setattr(queue, "redis_connection", _FakeRedis(), raising=False)
    token = security.issue_session()
    assert security.read_session(token) is True
    security.revoke_session(token)
    assert security.read_session(token) is False, "a logged-out cookie must stop working immediately"


def test_changing_the_password_invalidates_existing_sessions(monkeypatch):
    from app.core import security
    monkeypatch.setattr(settings, "app_secret_key", "k" * 40)
    monkeypatch.setattr(settings, "admin_password_hash", "pbkdf2_sha256$1$a$old")
    token = security.issue_session()
    assert security.read_session(token) is True
    monkeypatch.setattr(settings, "admin_password_hash", "pbkdf2_sha256$1$a$new")
    assert security.read_session(token) is False


def test_redis_outage_does_not_lock_the_owner_out(monkeypatch):
    import app.workers.queue as queue
    from app.core import security
    class Broken:
        def exists(self, *a, **k): raise ConnectionError("redis down")
    monkeypatch.setattr(settings, "app_secret_key", "k" * 40)
    monkeypatch.setattr(settings, "admin_password_hash", "pbkdf2_sha256$1$a$b")
    monkeypatch.setattr(queue, "redis_connection", Broken(), raising=False)
    assert security.read_session(security.issue_session()) is True


# ---------------------------------------------------------------- automation scheduling guard
def test_delayed_automation_runs_are_not_scheduled_twice(monkeypatch):
    import app.workers.queue as queue
    calls = []
    class Recorder:
        def enqueue_in(self, delay, fn, *args, **kwargs): calls.append(("in", args)); return object()
        def enqueue(self, fn, *args, **kwargs): calls.append(("now", args)); return object()
    monkeypatch.setattr(queue, "redis_connection", _FakeRedis(), raising=False)
    monkeypatch.setattr(queue, "campaign_queue", Recorder())
    monkeypatch.setattr(queue, "Retry", lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, "app.workers.jobs", type(sys)("app.workers.jobs"))
    sys.modules["app.workers.jobs"].process_automation_job = lambda *_: None
    assert queue.enqueue_automation_due("auto-1", 3600) is not None
    assert queue.enqueue_automation_due("auto-1", 3600) is None, "second chain for the same moment must be dropped"
    assert queue.enqueue_automation_due("auto-2", 3600) is not None, "other automations are unaffected"
    assert queue.enqueue_automation_due("auto-1", 0) is not None, "immediate runs are never suppressed"
    assert [c[0] for c in calls] == ["in", "in", "now"]


# ---------------------------------------------------------------- migrations
def _alembic_config(db_url):
    from alembic.config import Config
    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    return cfg


def test_frozen_baseline_builds_exactly_the_current_models(tmp_path, monkeypatch):
    """A fresh database must come out of `alembic upgrade head` identical to the ORM models (no drift)."""
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    url = f"sqlite:///{tmp_path / 'fresh.db'}"
    monkeypatch.setattr(settings, "database_url", url)
    command.upgrade(_alembic_config(url), "head")
    engine = create_engine(url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], f"migrations and models have drifted apart: {diff}"


def test_baseline_does_not_depend_on_live_models():
    source = (Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0001_initial_schema.py").read_text()
    code = source.split('"""', 2)[2]
    assert "from app" not in code and "import app" not in code and "Base." not in code and ".create_all(" not in code, \
        "the baseline must be an explicit snapshot, not generated from the live ORM models"


def test_legacy_database_is_upgraded_not_recreated(tmp_path, monkeypatch):
    """A database made by an earlier release (tables present, newer columns missing) must upgrade in place."""
    from alembic import command
    from sqlalchemy import text, inspect
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX IF EXISTS ix_contacts_subscription_status"))
        conn.execute(text("ALTER TABLE contacts DROP COLUMN subscription_status"))
        conn.execute(text("INSERT INTO contacts (id,email,first_name,last_name,attributes,consent_status) "
                          "VALUES ('c1','old@example.com','','','{}','subscribed')"))
    monkeypatch.setattr(settings, "database_url", url)
    command.upgrade(_alembic_config(url), "head")
    columns = {c["name"] for c in inspect(create_engine(url)).get_columns("contacts")}
    assert "subscription_status" in columns
    with create_engine(url).connect() as conn:
        assert conn.execute(text("SELECT subscription_status FROM contacts WHERE id='c1'")).scalar() == "subscribed"


def test_hosted_postgres_urls_are_normalised_for_psycopg3():
    from app.core.config import Settings
    for raw in ("postgres://u:p@h:5432/d", "postgresql://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"):
        assert Settings(database_url=raw).database_url == "postgresql+psycopg://u:p@h:5432/d"


def test_login_is_throttled_after_repeated_failures(monkeypatch):
    import app.workers.queue as queue
    class Counter(_FakeRedis):
        def incr(self, k): self.store[k] = int(self.store.get(k, 0)) + 1; return self.store[k]
        def get(self, k): return self.store.get(k)
        def expire(self, *a): return True
        def delete(self, k): self.store.pop(k, None)
    monkeypatch.setattr(queue, "redis_connection", Counter(), raising=False)
    monkeypatch.setattr(settings, "admin_password_hash", "pbkdf2_sha256$1$YQ==$b")
    client = TestClient(app)
    codes = [client.post("/api/v1/auth/login", json={"password": "wrong"}).status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]


def test_login_throttle_ignores_forged_forwarded_for_prefix(monkeypatch):
    import app.workers.queue as queue
    class Counter(_FakeRedis):
        def incr(self, k): self.store[k] = int(self.store.get(k, 0)) + 1; return self.store[k]
        def get(self, k): return self.store.get(k)
        def expire(self, *a): return True
        def delete(self, k): self.store.pop(k, None)
    monkeypatch.setattr(queue, "redis_connection", Counter(), raising=False)
    monkeypatch.setattr(settings, "admin_password_hash", "pbkdf2_sha256$1$YQ==$b")
    client = TestClient(app)
    # attacker prepends a new fake address every time; the proxies append the real client then the proxy itself
    codes = [client.post("/api/v1/auth/login", json={"password": "wrong"},
                         headers={"X-Forwarded-For": f"1.2.3.{i}, 203.0.113.7, 10.0.0.1"}).status_code for i in range(7)]
    assert codes == [401] * 5 + [429, 429]


def test_recovery_requeues_work_only_when_redis_was_reset(fk_client):
    from app.core.database import get_db
    from app.models.entities import Campaign, CampaignStatus
    from app.workers import queue, recover
    db = next(app.dependency_overrides[get_db]())
    soon = datetime.now(timezone.utc) + timedelta(hours=2)
    db.add_all([Campaign(name="a", subject="s", status=CampaignStatus.SCHEDULED, scheduled_at=soon),
                Campaign(name="b", subject="s", status=CampaignStatus.QUEUED),
                Campaign(name="c", subject="s", status=CampaignStatus.COMPLETED)])
    db.commit()
    calls = []
    import pytest as _p
    mp = _p.MonkeyPatch()
    mp.setattr(queue, "enqueue_campaign_at", lambda cid, when: calls.append(("at", cid)))
    mp.setattr(queue, "enqueue_campaign", lambda cid: calls.append(("now", cid)))
    mp.setattr(queue, "enqueue_automation_due", lambda aid, *a: calls.append(("auto", aid)))
    class R:
        def __init__(self): self.d = {}
        def get(self, k): return self.d.get(k)
        def set(self, k, v): self.d[k] = v
    r = R()
    try:
        first = recover.recover_if_redis_reset(db=db, redis=r)
        second = recover.recover_if_redis_reset(db=db, redis=r)
    finally:
        mp.undo()
    assert first == {"recovered": True, "campaigns": 2, "automations": 0}
    assert sorted(k for k, _ in calls) == ["at", "now"]
    assert second == {"recovered": False} and len(calls) == 2, "must not re-queue again once Redis is known good"


def test_all_in_one_mode_serves_spa_and_blocks_traversal(tmp_path):
    import subprocess, textwrap, os
    (tmp_path / "assets").mkdir(); (tmp_path / "index.html").write_text("<html>spa</html>"); (tmp_path / "assets" / "a.js").write_text("x"); (tmp_path / "home.html").write_text("<html>home</html>")
    (tmp_path.parent / "secret.txt").write_text("secret")
    code = textwrap.dedent("""
        from fastapi.testclient import TestClient
        from app.main import app
        c = TestClient(app)
        assert c.get("/").text == "<html>home</html>"
        assert c.get("/app").text == "<html>spa</html>"
        assert c.get("/campaigns/42").text == "<html>spa</html>"
        assert c.get("/assets/a.js").text == "x"
        assert c.get("/api/v1/nope-not-here").status_code in (401, 404)
        assert c.get("/..%2fsecret.txt").text == "<html>spa</html>"
        assert "default-src" in c.get("/").headers["content-security-policy"]
        assert c.get("/api/v1/health").status_code == 200
        print("ok")
    """)
    env = {**os.environ, "STATIC_DIR": str(tmp_path), "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=str(Path(__file__).resolve().parents[1]))
    assert out.stdout.strip().endswith("ok"), out.stdout + out.stderr
