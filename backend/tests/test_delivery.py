from datetime import datetime, timezone
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.domain.sending import SendResult
from app.models.entities import (
    AccountStatus, AccountType, Audience, AudienceContact, Campaign, CampaignRecipient,
    CampaignStatus, Contact, PoolMember, RecipientStatus, SendingAccount, SendingPool,
    Suppression,
)
from app.services import delivery


def make_db():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, autoflush=False, autocommit=False)()


def seed(db):
    audience = Audience(name='Customers')
    pool = SendingPool(name='Primary')
    account = SendingAccount(account_type=AccountType.SMTP, email='sender@example.com',
        status=AccountStatus.CONNECTED, config={}, encrypted_credentials='fake')
    contact = Contact(email='person@example.net', first_name='Ada', subscription_status='subscribed')
    db.add_all([audience, pool, account, contact]); db.flush()
    db.add_all([AudienceContact(audience_id=audience.id, contact_id=contact.id),
                PoolMember(pool_id=pool.id, account_id=account.id)])
    campaign = Campaign(name='Test', status=CampaignStatus.QUEUED, audience_id=audience.id,
        sending_pool_id=pool.id, subject='Hi {{first_name}}', html_body='<p>Hello {{first_name}}</p>')
    db.add(campaign); db.commit()
    recipient = CampaignRecipient(campaign_id=campaign.id, contact_id=contact.id,
        idempotency_key=f'{campaign.id}:{contact.id}', status=RecipientStatus.PENDING)
    db.add(recipient); db.commit()
    return campaign, recipient, contact, account


class FakeAdapter:
    def __init__(self, result):
        self.result = result
        self.messages = []
    def send(self, message):
        self.messages.append(message)
        return self.result


def test_delivery_sends_once_and_records_provider_result(monkeypatch):
    engine, db = make_db()
    try:
        campaign, recipient, _, account = seed(db)
        monkeypatch.setattr(delivery.settings, 'app_secret_key', 'test-secret')
        adapter = FakeAdapter(SendResult('provider-123', True))
        monkeypatch.setattr(delivery, '_adapter', lambda _: adapter)
        result = delivery.deliver_one(db, campaign, recipient, datetime.now(timezone.utc))
        saved = db.get(CampaignRecipient, recipient.id)
        assert result == 'sent'
        assert saved.status == RecipientStatus.SENT
        assert saved.provider_message_id == 'provider-123'
        assert adapter.messages[0].subject == 'Hi Ada'
        assert 'List-Unsubscribe' in adapter.messages[0].headers
        assert adapter.messages[0].headers['List-Unsubscribe-Post'] == 'List-Unsubscribe=One-Click'
        assert saved.assigned_account_id == account.id
        assert delivery.deliver_one(db, campaign, recipient) == 'skipped'
        assert len(adapter.messages) == 1
    finally:
        db.close(); engine.dispose()


def test_delivery_rechecks_global_suppression_before_sending(monkeypatch):
    engine, db = make_db()
    try:
        campaign, recipient, contact, _ = seed(db)
        db.add(Suppression(email=contact.email, reason='unsubscribe', source='test'))
        db.commit()
        adapter = FakeAdapter(SendResult('should-not-send', True))
        monkeypatch.setattr(delivery, '_adapter', lambda _: adapter)
        result = delivery.deliver_one(db, campaign, recipient)
        assert result == 'suppressed'
        assert db.get(CampaignRecipient, recipient.id).status == RecipientStatus.SUPPRESSED
        assert adapter.messages == []
    finally:
        db.close(); engine.dispose()


def test_uncertain_provider_result_is_not_retried_automatically(monkeypatch):
    engine, db = make_db()
    try:
        campaign, recipient, _, _ = seed(db)
        monkeypatch.setattr(delivery.settings, 'app_secret_key', 'test-secret')
        adapter = FakeAdapter(SendResult(None, False, True, 'timeout', 'provider timed out'))
        monkeypatch.setattr(delivery, '_adapter', lambda _: adapter)
        result = delivery.deliver_one(db, campaign, recipient)
        assert result == 'unknown'
        assert db.get(CampaignRecipient, recipient.id).status == RecipientStatus.UNKNOWN
        assert len(adapter.messages) == 1
    finally:
        db.close(); engine.dispose()


def test_one_click_unsubscribe_creates_global_suppression(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.core.database import get_db
    from app.core.security import make_unsubscribe_token
    from app.models.entities import Suppression

    engine, db = make_db()
    contact = Contact(email='leave@example.net', subscription_status='subscribed', consent_source='signup')
    db.add(contact); db.commit()
    factory = sessionmaker_for(engine)
    def override_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()
    monkeypatch.setattr(delivery.settings, 'app_secret_key', 'test-secret')
    app.dependency_overrides[get_db] = override_db
    try:
        token = make_unsubscribe_token(contact.email)
        with TestClient(app) as client:
            response = client.post(f'/api/v1/unsubscribe/{token}')
            assert response.status_code == 200
            assert response.json()['status'] == 'unsubscribed'
        check = factory()
        try:
            assert check.get(Contact, contact.id).subscription_status == 'unsubscribed'
            assert check.scalar(select(Suppression).where(Suppression.email == contact.email)) is not None
        finally:
            check.close()
    finally:
        app.dependency_overrides.clear()
        db.close(); engine.dispose()


def sessionmaker_for(engine):
    from sqlalchemy.orm import sessionmaker
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def test_campaign_worker_completes_campaign_and_records_counts(monkeypatch):
    engine, db = make_db()
    try:
        campaign, recipient, _, _ = seed(db)
        monkeypatch.setattr(delivery.settings, 'app_secret_key', 'test-secret')
        monkeypatch.setattr(delivery, '_adapter', lambda _: FakeAdapter(SendResult('provider-456', True)))
        result = delivery.process_campaign(campaign.id, db, sleep_seconds=0)
        assert result['status'] == 'completed'
        assert result['counts']['sent'] == 1
        assert db.get(CampaignRecipient, recipient.id).status == RecipientStatus.SENT
    finally:
        db.close(); engine.dispose()


def test_interrupted_sending_recipient_is_paused_for_manual_review():
    engine, db = make_db()
    try:
        campaign, recipient, _, _ = seed(db)
        recipient.status = RecipientStatus.SENDING
        recipient.claimed_at = datetime.now(timezone.utc)
        db.commit()
        result = delivery.process_campaign(campaign.id, db, sleep_seconds=0)
        assert result['status'] == 'paused'
        assert result['unknown'] == 1
        assert db.get(CampaignRecipient, recipient.id).status == RecipientStatus.UNKNOWN
        assert db.get(Campaign, campaign.id).status == CampaignStatus.PAUSED
    finally:
        db.close(); engine.dispose()



def test_account_daily_cap_is_reserved_across_campaigns():
    engine, db = make_db()
    try:
        campaign, recipient, contact, account = seed(db)
        account.daily_limit = 1
        recipient.status = RecipientStatus.SENT
        recipient.assigned_account_id = account.id
        recipient.sent_at = datetime.now(timezone.utc)
        another = Contact(email='second@example.net', subscription_status='subscribed')
        db.add(another); db.flush()
        db.add(AudienceContact(audience_id=campaign.audience_id, contact_id=another.id))
        second_recipient = CampaignRecipient(campaign_id=campaign.id, contact_id=another.id,
            idempotency_key=f'{campaign.id}:{another.id}', status=RecipientStatus.PENDING)
        db.add(second_recipient); db.commit()
        result = delivery.deliver_one(db, campaign, second_recipient)
        assert result == 'rate_limited'
        assert db.get(CampaignRecipient, second_recipient.id).status == RecipientStatus.PENDING
    finally:
        db.close(); engine.dispose()



def test_recipient_snapshot_is_not_expanded_after_delivery_starts():
    engine, db = make_db()
    try:
        campaign, recipient, _, _ = seed(db)
        first_count = delivery.prepare_recipients(db, campaign)
        assert first_count == 0  # the seed helper already created the one recipient row
        new_contact = Contact(email='late-joiner@example.net', subscription_status='subscribed')
        db.add(new_contact); db.flush()
        db.add(AudienceContact(audience_id=campaign.audience_id, contact_id=new_contact.id)); db.commit()
        assert delivery.prepare_recipients(db, campaign) == 0
        total = db.scalar(select(CampaignRecipient.id).where(CampaignRecipient.campaign_id == campaign.id))
        assert total == recipient.id
    finally:
        db.close(); engine.dispose()
