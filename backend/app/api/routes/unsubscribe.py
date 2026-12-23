from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.security import read_unsubscribe_token
from app.models.entities import Contact
from app.services.suppression import suppress

router = APIRouter(prefix="/unsubscribe")


def _unsubscribe(token: str, db: Session):
    email = read_unsubscribe_token(token)
    if not email:
        raise HTTPException(400, "This unsubscribe link is invalid or expired")
    contact = db.scalar(select(Contact).where(Contact.email == email))
    if contact:
        contact.subscription_status = "unsubscribed"
        db.commit()
    suppress(db, email, "unsubscribe", "one-click unsubscribe")
    return email


@router.get("/{token}", response_class=HTMLResponse)
def unsubscribe_confirmation(token: str):
    if not read_unsubscribe_token(token):
        raise HTTPException(400, "This unsubscribe link is invalid or expired")
    return HTMLResponse(f"""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Unsubscribe</title></head>
<body style="font-family:system-ui;max-width:560px;margin:12vh auto;padding:24px;color:#202534"><h1>Unsubscribe from emails</h1>
<p>Confirm that you no longer want to receive marketing emails from this sender.</p>
<form method="post"><button style="padding:12px 20px;border:0;border-radius:8px;background:#252d43;color:white;font-size:16px">Confirm unsubscribe</button></form></body></html>""")


@router.post("/{token}")
def unsubscribe_one_click(token: str, db: Session = Depends(get_db)):
    email = _unsubscribe(token, db)
    return {"status": "unsubscribed"}
