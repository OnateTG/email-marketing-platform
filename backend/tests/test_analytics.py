from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.core.database import Base, get_db
from app.core.config import settings
from app.models.entities import Campaign, CampaignRecipient, Contact, RecipientStatus


def test_provider_events_are_idempotent_and_hard_bounces_suppress(monkeypatch):
    engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
    Base.metadata.create_all(engine); Session=sessionmaker(bind=engine,autoflush=False)
    def override_db():
        db=Session()
        try: yield db
        finally: db.close()
    app.dependency_overrides[get_db]=override_db
    monkeypatch.setattr(settings,'provider_webhook_token','hook-secret')
    try:
        db=Session(); contact=Contact(email='bounce@example.test',subscription_status='subscribed')
        campaign=Campaign(name='Event test');db.add_all([contact,campaign]);db.flush(); contact_id=contact.id
        recipient=CampaignRecipient(campaign_id=campaign.id,contact_id=contact.id,idempotency_key='evt-test',status=RecipientStatus.SENT)
        db.add(recipient);db.commit();rid=recipient.id;cid=campaign.id;db.close()
        with TestClient(app) as client:
            payload={'events':[{'provider':'test','event_id':'bounce-1','event_type':'hard_bounce','recipient_id':rid,'email':'bounce@example.test'}]}
            assert client.post('/api/v1/analytics/events/provider',json=payload).status_code==401
            headers={'X-Provider-Webhook-Token':'hook-secret'}
            first=client.post('/api/v1/analytics/events/provider',json=payload,headers=headers)
            assert first.json()=={'accepted':1,'duplicates':0}
            second=client.post('/api/v1/analytics/events/provider',json=payload,headers=headers)
            assert second.json()=={'accepted':0,'duplicates':1}
            report=client.get(f'/api/v1/analytics/campaigns/{cid}').json()
            assert report['events']['hard_bounce']==1
        db=Session(); assert db.get(Contact,contact_id).subscription_status=='suppressed';db.close()
    finally:
        app.dependency_overrides.clear();engine.dispose();monkeypatch.setattr(settings,'provider_webhook_token','')


def test_tracking_open_and_click_are_recorded(monkeypatch):
    from app.api.routes.analytics import make_tracking_token
    engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
    Base.metadata.create_all(engine);Session=sessionmaker(bind=engine,autoflush=False)
    def override_db():
        db=Session()
        try: yield db
        finally: db.close()
    app.dependency_overrides[get_db]=override_db;monkeypatch.setattr(settings,'app_secret_key','test-secret')
    try:
        db=Session();c=Contact(email='open@example.test');campaign=Campaign(name='Tracking');db.add_all([c,campaign]);db.flush()
        r=CampaignRecipient(campaign_id=campaign.id,contact_id=c.id,idempotency_key='track-test');db.add(r);db.commit();token=make_tracking_token(r.id, 'https://example.com/path');db.close()
        with TestClient(app) as client:
            assert client.get(f'/api/v1/analytics/track/open/{token}').status_code==200
            click=client.get(f'/api/v1/analytics/track/click/{token}',follow_redirects=False)
            assert click.status_code==302 and click.headers['location']=='https://example.com/path'
            tampered=client.get(f'/api/v1/analytics/track/click/{token}',params={'url':'https://attacker.example'},follow_redirects=False)
            assert tampered.status_code==302 and tampered.headers['location']=='https://example.com/path'
        db=Session(); from app.models.entities import DeliveryEvent
        assert db.scalar(select(DeliveryEvent.id).where(DeliveryEvent.event_type=='open'))
        assert db.scalar(select(DeliveryEvent.id).where(DeliveryEvent.event_type=='click'))
        db.close()
    finally:
        app.dependency_overrides.clear();engine.dispose()
