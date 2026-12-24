from sqlalchemy import select, func
from sqlalchemy.orm import Session
from fastapi import APIRouter, Depends
from app.core.database import get_db
from app.models.entities import Contact, Campaign, CampaignStatus, CampaignRecipient, RecipientStatus, Automation, AutomationStatus, DeliveryEvent

router=APIRouter(prefix="/dashboard")
@router.get("/summary")
def summary(db: Session=Depends(get_db)):
    subscribers=db.scalar(select(func.count(Contact.id)).where(Contact.subscription_status=="subscribed")) or 0
    campaigns=db.scalar(select(func.count(Campaign.id)).where(Campaign.status == CampaignStatus.COMPLETED)) or 0
    active_automations=db.scalar(select(func.count(Automation.id)).where(Automation.status==AutomationStatus.ACTIVE)) or 0
    sent=db.scalar(select(func.count(CampaignRecipient.id)).where(CampaignRecipient.status.in_([RecipientStatus.SENT, RecipientStatus.DELIVERED]))) or 0
    clicks=db.scalar(select(func.count(func.distinct(DeliveryEvent.recipient_id))).where(DeliveryEvent.event_type=="click", DeliveryEvent.recipient_id.is_not(None))) or 0
    click_rate=round(clicks/sent*100,2) if sent else 0
    recent=db.execute(select(Campaign.id,Campaign.name,Campaign.status,Campaign.created_at).order_by(Campaign.created_at.desc()).limit(8)).all()
    return {"subscribers":subscribers,"campaigns_sent":campaigns,"click_rate":click_rate,
            "active_automations":active_automations,
            "recent_campaigns":[{"id":r.id,"name":r.name,"status":r.status.value if hasattr(r.status,"value") else r.status,"created_at":r.created_at} for r in recent]}
