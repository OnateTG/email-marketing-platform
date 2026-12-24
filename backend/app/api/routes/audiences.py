import csv, io
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query
from pydantic import BaseModel, Field, EmailStr
from sqlalchemy import select, func, or_
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models.entities import Audience, Campaign, Contact, AudienceContact, Suppression, new_id

router = APIRouter(prefix='/audiences')

class AudienceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = ''
class StatusUpdate(BaseModel):
    subscription_status: str

VALID_STATUSES = {'subscribed','unsubscribed','pending'}
FILTER_STATUSES = VALID_STATUSES | {'suppressed'}  # 'suppressed' is set automatically by bounces/complaints
def public_contact(c):
    return {'id':c.id,'email':c.email,'first_name':c.first_name,'last_name':c.last_name,
            'subscription_status':c.subscription_status,'consent_source':c.consent_source,
            'consent_at':c.consent_at,'attributes':c.attributes or {}}
def serialize(db, a):
    ids = select(AudienceContact.contact_id).where(AudienceContact.audience_id==a.id)
    contacts = db.scalars(select(Contact).where(Contact.id.in_(ids))).all()
    counts = {s:sum(1 for c in contacts if c.subscription_status==s) for s in FILTER_STATUSES}
    return {'id':a.id,'name':a.name,'description':a.description,'total':len(contacts),
            'subscribed':counts['subscribed'],'unsubscribed':counts['unsubscribed'],'pending':counts['pending'],'suppressed':counts['suppressed']}

@router.get('')
def list_audiences(db:Session=Depends(get_db)):
    return [serialize(db,a) for a in db.scalars(select(Audience).order_by(Audience.created_at.desc())).all()]

@router.post('')
def create_audience(payload:AudienceCreate, db:Session=Depends(get_db)):
    name=payload.name.strip()
    if not name: raise HTTPException(422,'Audience name is required')
    if db.scalar(select(Audience).where(func.lower(Audience.name)==name.lower())): raise HTTPException(409,'Audience name already exists')
    a=Audience(name=name,description=payload.description.strip()); db.add(a); db.commit(); db.refresh(a); return serialize(db,a)

@router.get('/{audience_id}')
def get_audience(audience_id:str, db:Session=Depends(get_db)):
    a=db.get(Audience,audience_id)
    if not a: raise HTTPException(404,'Audience not found')
    return serialize(db,a)

@router.delete('/{audience_id}',status_code=204)
def delete_audience(audience_id:str, db:Session=Depends(get_db)):
    a=db.get(Audience,audience_id)
    if not a: raise HTTPException(404,'Audience not found')
    used=db.scalar(select(func.count(Campaign.id)).where(Campaign.audience_id==audience_id)) or 0
    if used: raise HTTPException(409,f'This audience is used by {used} campaign(s). Delete or reassign them first.')
    db.delete(a); db.commit()

@router.get('/{audience_id}/contacts')
def list_contacts(audience_id:str,q:str='',status:str|None=None,limit:int=Query(200,ge=1,le=500),offset:int=0,db:Session=Depends(get_db)):
    if not db.get(Audience,audience_id): raise HTTPException(404,'Audience not found')
    stmt=select(Contact).join(AudienceContact).where(AudienceContact.audience_id==audience_id)
    if q: stmt=stmt.where(or_(Contact.email.ilike(f'%{q}%'),Contact.first_name.ilike(f'%{q}%'),Contact.last_name.ilike(f'%{q}%')))
    if status:
        if status not in FILTER_STATUSES: raise HTTPException(422,'Invalid subscription status')
        stmt=stmt.where(Contact.subscription_status==status)
    return [public_contact(c) for c in db.scalars(stmt.order_by(Contact.email).offset(offset).limit(limit)).all()]

@router.post('/{audience_id}/import')
async def import_contacts(audience_id:str,file:UploadFile=File(...),db:Session=Depends(get_db)):
    a=db.get(Audience,audience_id)
    if not a: raise HTTPException(404,'Audience not found')
    if not file.filename or not file.filename.lower().endswith('.csv'): raise HTTPException(415,'Upload a CSV file')
    raw=await file.read(10*1024*1024+1)
    if len(raw)>10*1024*1024: raise HTTPException(413,'CSV exceeds 10 MB')
    try: rows=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    except UnicodeDecodeError: raise HTTPException(400,'CSV must be UTF-8 encoded')
    if not rows.fieldnames or 'email' not in {x.strip().lower() for x in rows.fieldnames}: raise HTTPException(400,'CSV must contain an email column')
    header={x.strip().lower():x for x in rows.fieldnames}; imported=updated=skipped=0; errors=[]
    parsed=list(enumerate(rows,2))
    emails={(r.get(header['email']) or '').strip().lower() for _,r in parsed}
    emails={e for e in emails if e and '@' in e and len(e)<=320}
    contacts={}; suppressed_set=set(); unsub_set=set(); member_ids=set()
    elist=list(emails)
    for i in range(0,len(elist),500):
        chunk=elist[i:i+500]
        for c in db.scalars(select(Contact).where(Contact.email.in_(chunk))): contacts[c.email]=c
        for em,reason in db.execute(select(Suppression.email,Suppression.reason).where(Suppression.email.in_(chunk))):
            suppressed_set.add(em)
            if reason=='unsubscribe': unsub_set.add(em)
    member_ids=set(db.scalars(select(AudienceContact.contact_id).where(AudienceContact.audience_id==audience_id)))
    new_members=[]
    for line,row in parsed:
        email=(row.get(header['email']) or '').strip().lower()
        if not email or '@' not in email or len(email)>320: skipped+=1; errors.append({'row':line,'reason':'Invalid email'}); continue
        contact=contacts.get(email)
        if not contact:
            contact=Contact(id=new_id(),email=email); db.add(contact); contacts[email]=contact; imported+=1
        else: updated+=1
        if 'first_name' in header: contact.first_name=(row.get(header['first_name']) or '').strip()[:120]
        if 'last_name' in header: contact.last_name=(row.get(header['last_name']) or '').strip()[:120]
        if 'consent_source' in header and (row.get(header['consent_source']) or '').strip():
            contact.consent_source=(row.get(header['consent_source']) or '').strip()[:200]
            contact.consent_at=contact.consent_at or datetime.now(timezone.utc)
        if contact.id not in member_ids: new_members.append(contact.id); member_ids.add(contact.id)
        requested=(row.get(header.get('subscription_status','') or '') or '').strip().lower() if 'subscription_status' in header else ''
        if email in suppressed_set: contact.subscription_status='unsubscribed'
        elif requested == 'unsubscribed':
            contact.subscription_status='unsubscribed'
            if email not in unsub_set: db.add(Suppression(email=email,reason='unsubscribe',source='csv_import')); unsub_set.add(email); suppressed_set.add(email)
        elif requested == 'subscribed': contact.subscription_status = 'subscribed' if contact.consent_source else 'pending'
        elif requested in VALID_STATUSES: contact.subscription_status=requested
        elif contact.subscription_status not in VALID_STATUSES: contact.subscription_status='pending'
    db.flush()  # contacts must exist before memberships (no ORM relationship orders these inserts)
    db.add_all([AudienceContact(audience_id=audience_id,contact_id=cid) for cid in new_members])
    db.commit()
    return {'imported':imported,'updated':updated,'skipped':skipped,'errors':errors[:100],**serialize(db,a)}

@router.post('/{audience_id}/contacts/{contact_id}/status')
def update_status(audience_id:str,contact_id:str,payload:StatusUpdate,db:Session=Depends(get_db)):
    if payload.subscription_status not in VALID_STATUSES: raise HTTPException(422,'Invalid subscription status')
    c=db.get(Contact,contact_id)
    membership=db.scalar(select(AudienceContact.id).where(AudienceContact.audience_id==audience_id,AudienceContact.contact_id==contact_id))
    if not c or not membership: raise HTTPException(404,'Contact not found in audience')
    if payload.subscription_status=='subscribed':
        if not c.consent_source: raise HTTPException(409,'A recorded consent source is required before subscribing')
        if db.scalar(select(Suppression.id).where(Suppression.email==c.email).limit(1)): raise HTTPException(409,'This address is globally suppressed')
    c.subscription_status=payload.subscription_status
    if payload.subscription_status == 'unsubscribed':
        exists=db.scalar(select(Suppression.id).where(Suppression.email==c.email,Suppression.reason=='unsubscribe'))
        if not exists: db.add(Suppression(email=c.email,reason='unsubscribe',source='audience_status_update'))
    db.commit(); db.refresh(c); return public_contact(c)
