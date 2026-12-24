from datetime import datetime, timezone
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.core.database import Base, get_db
from app.models.entities import (
    Automation, AutomationEnrollment, AutomationStep, Campaign, CampaignRecipient,
    DeliveryEvent, Contact, EnrollmentStatus, RecipientStatus,
)


def test_performance_trends_compare_export_and_automation_report():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    try:
        db = Session()
        contact = Contact(email='report@example.test')
        first = Campaign(name='Spring update')
        second = Campaign(name='Product notes')
        automation = Automation(name='Welcome journey')
        db.add_all([contact, first, second, automation])
        db.flush()
        recipient = CampaignRecipient(campaign_id=first.id, contact_id=contact.id,
            idempotency_key='report-1', status=RecipientStatus.DELIVERED,
            sent_at=datetime(2026, 12, 20, 12, tzinfo=timezone.utc))
        db.add(recipient)
        db.flush()
        db.add_all([
            DeliveryEvent(provider='test', provider_event_id='r-delivery', event_type='delivery',
                recipient_id=recipient.id, campaign_id=first.id,
                occurred_at=datetime(2026, 12, 20, 12, tzinfo=timezone.utc)),
            DeliveryEvent(provider='test', provider_event_id='r-open', event_type='open',
                recipient_id=recipient.id, campaign_id=first.id,
                occurred_at=datetime(2026, 12, 20, 13, tzinfo=timezone.utc)),
            AutomationEnrollment(automation_id=automation.id, contact_id=contact.id,
                status=EnrollmentStatus.COMPLETED),
            AutomationStep(automation_id=automation.id, position=1,
                campaign_id=second.id, delay_minutes=60),
        ])
        db.commit()
        first_id, second_id = first.id, second.id
        db.close()
        with TestClient(app) as client:
            params = {'start_date': '2026-12-20', 'end_date': '2026-12-21'}
            report = client.get('/api/v1/reports/performance', params=params)
            assert report.status_code == 200
            row = next(x for x in report.json()['campaigns'] if x['campaign_id'] == first_id)
            assert row['delivered'] == 1 and row['unique_opens'] == 1
            trends = client.get('/api/v1/reports/trends', params=params).json()['series']
            assert len(trends) == 2 and trends[0]['delivery'] == 1 and trends[0]['open'] == 1
            comparison = client.get('/api/v1/reports/compare', params={**params,
                'campaign_ids': [first_id, second_id]})
            assert comparison.status_code == 200 and len(comparison.json()['campaigns']) == 2
            assert client.get('/api/v1/reports/compare', params={**params,
                'campaign_ids': [first_id, 'missing']}).status_code == 404
            csv_response = client.get('/api/v1/reports/export.csv', params=params)
            assert csv_response.status_code == 200
            assert 'text/csv' in csv_response.headers['content-type']
            assert 'Spring update' in csv_response.text
            automation_report = client.get('/api/v1/reports/automations').json()['automations'][0]
            assert automation_report['enrollments']['completed'] == 1
            assert len(automation_report['steps']) == 1
            assert client.get('/api/v1/reports/performance', params={
                'start_date': '2026-12-22', 'end_date': '2026-12-20'}).status_code == 400
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
