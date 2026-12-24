from fastapi import APIRouter, Response
from sqlalchemy import text
from app.core.database import engine
from app.workers.queue import redis_connection

router = APIRouter()

@router.get("/health")
def health():
    """Liveness check: the API process is responding."""
    return {"status": "ok", "service": "api"}

@router.get("/health/ready")
def readiness(response: Response):
    """Readiness check for database and Redis dependencies."""
    checks = {}
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "unavailable"
    try:
        redis_connection.ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "unavailable"
    ready = all(value == "ok" for value in checks.values())
    response.status_code = 200 if ready else 503
    return {"status": "ready" if ready else "not_ready", "checks": checks}

@router.get("/health/workers")
def worker_health(response: Response):
    """Report whether an RQ worker has checked in recently."""
    from datetime import datetime, timezone
    try:
        from rq import Worker
        workers = Worker.all(connection=redis_connection)
        now = datetime.now(timezone.utc)
        active = []
        for worker in workers:
            heartbeat = getattr(worker, "last_heartbeat", None)
            if heartbeat and heartbeat.tzinfo is None:
                heartbeat = heartbeat.replace(tzinfo=timezone.utc)
            age = (now - heartbeat).total_seconds() if heartbeat else None
            active.append({"name": worker.name, "state": getattr(worker, "state", "unknown"),
                           "heartbeat_age_seconds": round(age, 1) if age is not None else None,
                           "healthy": age is not None and age <= 120})
        healthy = any(item["healthy"] for item in active)
        response.status_code = 200 if healthy else 503
        return {"status": "healthy" if healthy else "unavailable", "workers": active,
                "queue": "campaigns", "worker_count": len(active)}
    except Exception:
        response.status_code = 503
        return {"status": "unavailable", "workers": [], "queue": "campaigns"}
