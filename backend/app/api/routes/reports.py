from __future__ import annotations

import csv
import io
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.entities import (
    Automation, AutomationEnrollment, AutomationStep, Campaign, CampaignRecipient,
    DeliveryEvent, EnrollmentStatus, RecipientStatus,
)

router = APIRouter(prefix="/reports", tags=["performance reports"])
EVENTS = ("delivery", "hard_bounce", "soft_bounce", "complaint", "open", "click")


def _csv_safe(value):
    """Prefix cells that a spreadsheet would execute as formulas (campaign names are user-controlled)."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _bounds(start: date, end: date):
    if end < start:
        raise HTTPException(400, "end_date must be on or after start_date")
    if (end - start).days > 366:
        raise HTTPException(400, "Report range cannot exceed 367 calendar days")
    return datetime.combine(start, time.min), datetime.combine(end + timedelta(days=1), time.min)


def _campaign_row(db: Session, campaign: Campaign, start: datetime, end: datetime):
    recipients = db.scalar(select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.campaign_id == campaign.id,
        CampaignRecipient.sent_at >= start, CampaignRecipient.sent_at < end,
    )) or 0
    status_counts = {s.value: db.scalar(select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.campaign_id == campaign.id, CampaignRecipient.sent_at >= start,
        CampaignRecipient.sent_at < end, CampaignRecipient.status == s,
    )) or 0 for s in RecipientStatus}
    counts = {kind: db.scalar(select(func.count(DeliveryEvent.id)).where(
        DeliveryEvent.campaign_id == campaign.id, DeliveryEvent.event_type == kind,
        DeliveryEvent.occurred_at >= start, DeliveryEvent.occurred_at < end,
    )) or 0 for kind in EVENTS}
    unique = {kind: db.scalar(select(func.count(func.distinct(DeliveryEvent.recipient_id))).where(
        DeliveryEvent.campaign_id == campaign.id, DeliveryEvent.event_type == kind,
        DeliveryEvent.occurred_at >= start, DeliveryEvent.occurred_at < end,
    )) or 0 for kind in ("open", "click")}
    delivered = counts["delivery"]
    sent = status_counts.get("sent", 0) + status_counts.get("delivered", 0) + status_counts.get("bounced", 0)
    denominator = delivered or sent
    rate = lambda n, d: round(n * 100 / d, 2) if d else 0.0
    return {
        "campaign_id": campaign.id, "name": campaign.name, "sent": sent,
        "recipient_records": recipients, "delivered": delivered,
        "hard_bounces": counts["hard_bounce"], "soft_bounces": counts["soft_bounce"],
        "complaints": counts["complaint"], "opens": counts["open"], "clicks": counts["click"],
        "unique_opens": unique["open"], "unique_clicks": unique["click"],
        "delivery_rate": rate(delivered, sent),
        "bounce_rate": rate(counts["hard_bounce"] + counts["soft_bounce"], sent),
        "complaint_rate": rate(counts["complaint"], sent),
        "open_rate": rate(unique["open"], denominator),
        "click_rate": rate(unique["click"], denominator),
    }


@router.get("/performance")
def performance_report(
    start_date: date = Query(default_factory=lambda: date.today() - timedelta(days=29)),
    end_date: date = Query(default_factory=date.today),
    db: Session = Depends(get_db),
):
    start, end = _bounds(start_date, end_date)
    campaigns = db.scalars(select(Campaign).order_by(Campaign.created_at.desc())).all()
    rows = [_campaign_row(db, c, start, end) for c in campaigns]
    totals = {key: sum(row[key] for row in rows) for key in (
        "sent", "recipient_records", "delivered", "hard_bounces", "soft_bounces",
        "complaints", "opens", "clicks", "unique_opens", "unique_clicks")}
    return {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
            "campaigns": rows, "totals": totals}


@router.get("/trends")
def performance_trends(
    start_date: date = Query(default_factory=lambda: date.today() - timedelta(days=29)),
    end_date: date = Query(default_factory=date.today),
    db: Session = Depends(get_db),
):
    start, end = _bounds(start_date, end_date)
    rows = db.execute(select(DeliveryEvent.occurred_at, DeliveryEvent.event_type).where(
        DeliveryEvent.occurred_at >= start, DeliveryEvent.occurred_at < end,
        DeliveryEvent.event_type.in_(EVENTS),
    )).all()
    days: dict[str, dict] = {}
    cursor = start_date
    while cursor <= end_date:
        days[cursor.isoformat()] = {kind: 0 for kind in EVENTS}
        cursor += timedelta(days=1)
    for occurred_at, kind in rows:
        day = occurred_at.date().isoformat()
        if day in days and kind in EVENTS:
            days[day][kind] += 1
    return {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
            "series": [{"date": day, **counts} for day, counts in days.items()]}


@router.get("/compare")
def compare_campaigns(
    campaign_ids: Annotated[list[str], Query(min_length=2, max_length=10)],
    start_date: date = Query(default_factory=lambda: date.today() - timedelta(days=29)),
    end_date: date = Query(default_factory=date.today),
    db: Session = Depends(get_db),
):
    start, end = _bounds(start_date, end_date)
    campaigns = db.scalars(select(Campaign).where(Campaign.id.in_(campaign_ids))).all()
    found = {c.id for c in campaigns}
    missing = [cid for cid in campaign_ids if cid not in found]
    if missing:
        raise HTTPException(404, f"Campaigns not found: {', '.join(missing)}")
    return {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
            "campaigns": [_campaign_row(db, c, start, end) for c in campaigns]}


@router.get("/automations")
def automation_report(db: Session = Depends(get_db)):
    result = []
    automations = db.scalars(select(Automation).order_by(Automation.name)).all()
    for automation in automations:
        statuses = {s.value: db.scalar(select(func.count(AutomationEnrollment.id)).where(
            AutomationEnrollment.automation_id == automation.id, AutomationEnrollment.status == s,
        )) or 0 for s in EnrollmentStatus}
        steps = db.scalars(select(AutomationStep).where(
            AutomationStep.automation_id == automation.id).order_by(AutomationStep.position)).all()
        result.append({"automation_id": automation.id, "name": automation.name,
                       "status": automation.status.value, "enrollments": statuses,
                       "steps": [{"position": step.position, "campaign_id": step.campaign_id,
                                  "delay_minutes": step.delay_minutes} for step in steps]})
    return {"automations": result}


@router.get("/export.csv")
def export_performance_csv(
    start_date: date = Query(default_factory=lambda: date.today() - timedelta(days=29)),
    end_date: date = Query(default_factory=date.today),
    db: Session = Depends(get_db),
):
    start, end = _bounds(start_date, end_date)
    campaigns = db.scalars(select(Campaign).order_by(Campaign.name)).all()
    output = io.StringIO()
    fields = ["campaign_id", "name", "sent", "recipient_records", "delivered", "hard_bounces",
              "soft_bounces", "complaints", "opens", "clicks", "unique_opens", "unique_clicks",
              "delivery_rate", "bounce_rate", "complaint_rate", "open_rate", "click_rate"]
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for campaign in campaigns:
        writer.writerow({k: _csv_safe(v) for k, v in _campaign_row(db, campaign, start, end).items()})
    output.seek(0)
    filename = f"doven-performance-{start_date.isoformat()}-{end_date.isoformat()}.csv"
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})
