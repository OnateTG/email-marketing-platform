from redis import Redis
from rq import Queue, Retry
from datetime import datetime, timezone, timedelta
from app.core.config import settings

redis_connection = Redis.from_url(settings.redis_url)
campaign_queue = Queue("campaigns", connection=redis_connection, default_timeout=3600)


def enqueue_campaign(campaign_id: str):
    from app.workers.jobs import process_campaign_job
    return campaign_queue.enqueue(process_campaign_job, campaign_id, job_timeout=3600, retry=Retry(max=2, interval=[60, 300]))


def enqueue_campaign_at(campaign_id: str, when: datetime):
    from app.workers.jobs import process_campaign_job
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return campaign_queue.enqueue_at(when, process_campaign_job, campaign_id, job_timeout=3600, retry=Retry(max=2, interval=[60, 300]))


def enqueue_campaign_after(campaign_id: str, delay_seconds: int = 300):
    from app.workers.jobs import process_campaign_job
    return campaign_queue.enqueue_in(timedelta(seconds=delay_seconds),
                                     process_campaign_job, campaign_id, job_timeout=3600, retry=Retry(max=2, interval=[60, 300]))


def enqueue_automation_due(automation_id: str, delay_seconds: int = 0):
    from app.workers.jobs import process_automation_job
    if delay_seconds > 0:
        # Every automation job reschedules itself for the next due enrolment, and every enrol/event
        # call also starts one, so without a guard the number of self-rescheduling chains grows with
        # every event. De-duplicate delayed runs per automation in 5-second buckets (best effort: the
        # job lock still guarantees only one run at a time, this just stops chains multiplying).
        bucket = int((datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)).timestamp()) // 5
        try:
            first = redis_connection.set(f"doven:autosched:{automation_id}:{bucket}", "1", nx=True, ex=delay_seconds + 3600)
        except Exception:
            first = True  # if the guard itself fails, scheduling twice is safer than not scheduling
        if not first:
            return None
        return campaign_queue.enqueue_in(timedelta(seconds=delay_seconds), process_automation_job, automation_id,
                                         job_timeout=3600, retry=Retry(max=2, interval=[60, 300]))
    return campaign_queue.enqueue(process_automation_job, automation_id, job_timeout=3600,
                                  retry=Retry(max=2, interval=[60, 300]))
