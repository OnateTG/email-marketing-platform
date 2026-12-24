from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models.entities import SendingPool, PoolMember, SendingAccount, AccountStatus, Campaign

router = APIRouter(prefix="/pools")

class PoolCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""

class MemberAdd(BaseModel):
    account_id: str
    weight: int = Field(default=1, ge=1, le=100)

def serialize_pool(db: Session, pool: SendingPool):
    members = db.scalars(select(PoolMember).where(PoolMember.pool_id == pool.id)).all()
    accounts = {a.id: a for a in db.scalars(select(SendingAccount).where(
        SendingAccount.id.in_([m.account_id for m in members])
    )).all()} if members else {}
    return {
        "id": pool.id, "name": pool.name, "description": pool.description, "active": pool.active,
        "members": [{
            "id": m.id, "account_id": m.account_id, "email": accounts[m.account_id].email,
            "type": accounts[m.account_id].account_type.value,
            "status": accounts[m.account_id].status.value, "enabled": m.enabled, "weight": m.weight
        } for m in members if m.account_id in accounts]
    }

@router.get("")
def list_pools(db: Session = Depends(get_db)):
    return [serialize_pool(db, p) for p in db.scalars(select(SendingPool)).all()]

@router.post("")
def create_pool(payload: PoolCreate, db: Session = Depends(get_db)):
    if db.scalar(select(SendingPool).where(SendingPool.name == payload.name.strip())):
        raise HTTPException(status_code=409, detail="A pool with this name already exists")
    pool = SendingPool(name=payload.name.strip(), description=payload.description)
    db.add(pool)
    db.commit()
    db.refresh(pool)
    return serialize_pool(db, pool)

@router.post("/{pool_id}/members")
def add_member(pool_id: str, payload: MemberAdd, db: Session = Depends(get_db)):
    pool = db.get(SendingPool, pool_id)
    account = db.get(SendingAccount, payload.account_id)
    if not pool or not account:
        raise HTTPException(status_code=404, detail="Pool or sending account not found")
    if account.status != AccountStatus.CONNECTED:
        raise HTTPException(status_code=409, detail="Only connected accounts can join a sending pool")
    existing = db.scalar(select(PoolMember).where(
        PoolMember.pool_id == pool_id, PoolMember.account_id == payload.account_id
    ))
    if existing:
        existing.enabled, existing.weight = True, payload.weight
    else:
        db.add(PoolMember(pool_id=pool_id, account_id=payload.account_id, weight=payload.weight))
    db.commit()
    return serialize_pool(db, pool)

@router.delete("/{pool_id}/members/{account_id}", status_code=204)
def remove_member(pool_id: str, account_id: str, db: Session = Depends(get_db)):
    member = db.scalar(select(PoolMember).where(
        PoolMember.pool_id == pool_id, PoolMember.account_id == account_id
    ))
    if not member:
        raise HTTPException(status_code=404, detail="Pool member not found")
    db.delete(member)
    db.commit()

@router.delete("/{pool_id}", status_code=204)
def delete_pool(pool_id: str, db: Session = Depends(get_db)):
    pool = db.get(SendingPool, pool_id)
    if not pool:
        raise HTTPException(status_code=404, detail="Sending pool not found")
    used = db.scalar(select(func.count(Campaign.id)).where(Campaign.sending_pool_id == pool_id)) or 0
    if used:
        raise HTTPException(status_code=409, detail=f"This pool is used by {used} campaign(s). Delete or reassign them first.")
    db.delete(pool)
    db.commit()
