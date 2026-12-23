"""Re-queue work that lives only in Redis after Redis lost its data.

Free Redis hosting (e.g. Render's free Key Value) is in-memory and is wiped on restart, which silently drops
scheduled campaigns. The database is the source of truth, so at boot, if the sentinel key is missing (Redis was
reset or is new), put scheduled / queued / sending campaigns and active automations back on the queue.
Re-running is safe: jobs hold a per-campaign lock and processing is driven by the stored status."""
from datetime import datetime, timezone
from sqlalchemy import select

SENTINEL = "doven:boot-sentinel"


def recover_if_redis_reset(db=None, redis=None) -> dict:
    from app.core.database import SessionLocal
    from app.models.entities import Automation, AutomationStatus, Campaign, CampaignStatus
    from app.workers import queue
    redis = redis or queue.redis_connection
    if redis.get(SENTINEL):
        return {"recovered": False}
    own = db is None
    db = db or SessionLocal()
    campaigns = automations = 0
    try:
        now = datetime.now(timezone.utc)
        for c in db.scalars(select(Campaign).where(Campaign.status.in_([CampaignStatus.SCHEDULED, CampaignStatus.QUEUED, CampaignStatus.SENDING]))):
            when = c.scheduled_at
            if c.status == CampaignStatus.SCHEDULED and when is not None:
                when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
                (queue.enqueue_campaign_at(c.id, when) if when > now else queue.enqueue_campaign(c.id))
            else:
                queue.enqueue_campaign(c.id)
            campaigns += 1
        for a in db.scalars(select(Automation).where(Automation.status == AutomationStatus.ACTIVE)):
            queue.enqueue_automation_due(a.id); automations += 1
    finally:
        if own:
            db.close()
    redis.set(SENTINEL, "1")
    return {"recovered": True, "campaigns": campaigns, "automations": automations}


if __name__ == "__main__":
    try:
        print("recovery:", recover_if_redis_reset())
    except Exception as exc:  # never block startup
        print("recovery skipped:", exc)
