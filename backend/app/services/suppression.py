from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models.entities import Suppression

def is_suppressed(db: Session, email: str) -> bool:
    normalized = email.strip().lower()
    return db.scalar(select(Suppression.id).where(Suppression.email == normalized).limit(1)) is not None

def suppress(db: Session, email: str, reason: str, source: str = "") -> Suppression:
    normalized = email.strip().lower()
    existing = db.scalar(select(Suppression).where(
        Suppression.email == normalized, Suppression.reason == reason
    ))
    if existing:
        return existing
    record = Suppression(email=normalized, reason=reason, source=source)
    db.add(record)
    db.commit()
    db.refresh(record)
    return record
