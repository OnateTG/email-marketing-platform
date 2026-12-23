from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.core.database import Base, get_db


def test_audience_import_and_campaign_validation():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    def override_db():
        db = session()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            created = client.post('/api/v1/audiences', json={'name': 'Newsletter'}).json()
            aid = created['id']
            imported = client.post(
                f'/api/v1/audiences/{aid}/import',
                files={'file': ('contacts.csv', 'email,first_name,consent_source,subscription_status\na@example.com,Ada,signup form,subscribed\n', 'text/csv')},
            )
            assert imported.status_code == 200
            assert imported.json()['subscribed'] == 1
            campaign = client.post('/api/v1/campaigns', json={
                'name': 'Monthly update', 'audience_id': aid,
                'subject': 'Hello', 'html_body': '<p>Hi</p>',
            })
            assert campaign.status_code == 200
            validation = client.post(f"/api/v1/campaigns/{campaign.json()['id']}/validate")
            assert validation.status_code == 200
            assert validation.json()['valid'] is False
            assert any('sending pool' in error for error in validation.json()['errors'])
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_csv_cannot_subscribe_without_consent_source():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    def override_db():
        db = session()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            aid = client.post('/api/v1/audiences', json={'name': 'No consent'}).json()['id']
            result = client.post(
                f'/api/v1/audiences/{aid}/import',
                files={'file': ('contacts.csv', 'email,subscription_status\nno-consent@example.com,subscribed\n', 'text/csv')},
            )
            assert result.status_code == 200
            assert result.json()['pending'] == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_ready_campaign_is_enqueued_and_exposes_delivery_stats(monkeypatch):
    import sys
    import types
    from app.core.config import settings
    from app.models.entities import AccountStatus, AccountType, PoolMember, SendingAccount, SendingPool

    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    def override_db():
        db = session()
        try:
            yield db
        finally:
            db.close()
    calls = []
    queue_stub = types.ModuleType('app.workers.queue')
    queue_stub.enqueue_campaign = lambda campaign_id: calls.append(('now', campaign_id))
    queue_stub.enqueue_campaign_at = lambda campaign_id, when: calls.append(('at', campaign_id))
    monkeypatch.setitem(sys.modules, 'app.workers.queue', queue_stub)
    monkeypatch.setattr(settings, 'app_secret_key', 'test-secret')
    app.dependency_overrides[get_db] = override_db
    try:
        db = session()
        pool = SendingPool(name='Ready pool')
        account = SendingAccount(account_type=AccountType.SMTP, email='sender@sample.test',
            status=AccountStatus.CONNECTED, config={}, encrypted_credentials='test-encrypted')
        db.add_all([pool, account]); db.flush()
        db.add(PoolMember(pool_id=pool.id, account_id=account.id)); db.commit()
        pool_id = pool.id
        db.close()
        with TestClient(app) as client:
            aid = client.post('/api/v1/audiences', json={'name': 'Opted in'}).json()['id']
            imported = client.post(f'/api/v1/audiences/{aid}/import', files={
                'file': ('opted-in.csv', 'email,consent_source,subscription_status\nmember@example.net,web signup,subscribed\n', 'text/csv')
            })
            assert imported.status_code == 200
            campaign = client.post('/api/v1/campaigns', json={
                'name': 'Welcome', 'audience_id': aid, 'sending_pool_id': pool_id,
                'subject': 'Welcome', 'text_body': 'Hello there'
            }).json()
            scheduled = client.post(f"/api/v1/campaigns/{campaign['id']}/schedule")
            assert scheduled.status_code == 200
            assert scheduled.json()['status'] == 'queued'
            assert calls == [('now', campaign['id'])]
            stats = client.get(f"/api/v1/campaigns/{campaign['id']}/stats")
            assert stats.status_code == 200
            assert stats.json()['campaign_status'] == 'queued'
            paused = client.post(f"/api/v1/campaigns/{campaign['id']}/pause")
            assert paused.status_code == 200 and paused.json()['status'] == 'paused'
            resumed = client.post(f"/api/v1/campaigns/{campaign['id']}/resume")
            assert resumed.status_code == 200 and resumed.json()['status'] == 'queued'
            assert calls == [('now', campaign['id']), ('now', campaign['id'])]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_campaign_draft_can_be_saved_without_audience_or_pool():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    def override_db():
        db = Session()
        try: yield db
        finally: db.close()
    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            response = client.post('/api/v1/campaigns', json={'name': 'Incomplete draft'})
            assert response.status_code == 200
            assert response.json()['audience_id'] is None
            assert response.json()['sending_pool_id'] is None
            validation = client.post(f"/api/v1/campaigns/{response.json()['id']}/validate")
            assert validation.status_code == 200
            assert validation.json()['valid'] is False
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
