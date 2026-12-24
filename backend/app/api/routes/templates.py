from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models.entities import EmailTemplate

router = APIRouter(prefix="/templates")
class TemplateInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    subject: str = Field(default="", max_length=500)
    html_body: str = ""
    text_body: str = ""

def dump(t):
    return {"id": t.id, "name": t.name, "subject": t.subject, "html_body": t.html_body,
            "text_body": t.text_body, "created_at": t.created_at}

@router.get("")
def list_templates(db: Session = Depends(get_db)):
    return [dump(t) for t in db.scalars(select(EmailTemplate).order_by(EmailTemplate.created_at.desc())).all()]

@router.post("")
def create_template(p: TemplateInput, db: Session = Depends(get_db)):
    name = p.name.strip()
    if not name: raise HTTPException(422, "Template name is required")
    if db.scalar(select(EmailTemplate.id).where(func.lower(EmailTemplate.name) == name.lower())):
        raise HTTPException(409, "A template with this name already exists")
    t = EmailTemplate(name=name, subject=p.subject, html_body=p.html_body, text_body=p.text_body)
    db.add(t); db.commit(); db.refresh(t); return dump(t)

@router.put("/{template_id}")
def update_template(template_id: str, p: TemplateInput, db: Session = Depends(get_db)):
    t = db.get(EmailTemplate, template_id)
    if not t: raise HTTPException(404, "Template not found")
    name=p.name.strip()
    duplicate=db.scalar(select(EmailTemplate.id).where(func.lower(EmailTemplate.name)==name.lower(), EmailTemplate.id!=t.id))
    if duplicate: raise HTTPException(409, "A template with this name already exists")
    t.name=name; t.subject=p.subject; t.html_body=p.html_body; t.text_body=p.text_body
    db.commit(); db.refresh(t); return dump(t)

@router.delete("/{template_id}", status_code=204)
def delete_template(template_id: str, db: Session = Depends(get_db)):
    t=db.get(EmailTemplate, template_id)
    if not t: raise HTTPException(404, "Template not found")
    db.delete(t); db.commit()
