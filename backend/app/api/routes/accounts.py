import json
from urllib.parse import urlencode
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field
from typing import Literal
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.database import get_db
from app.core.security import decrypt_secret, encrypt_secret, make_oauth_state, validate_oauth_state
from app.models.entities import SendingAccount, AccountType, AccountStatus, CampaignRecipient
from app.services.accounts import create_smtp_account, normalize_email, verify_smtp

router = APIRouter(prefix="/accounts")

class SMTPVerify(BaseModel):
    email: EmailStr
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(ge=1, le=65535)
    security: Literal["ssl", "starttls", "none"] = "starttls"
    username: str = ""
    password: str = ""

class SMTPCreate(SMTPVerify):
    display_name: str = ""
    daily_limit: int | None = Field(default=None, ge=1)
    hourly_limit: int | None = Field(default=None, ge=1)

def public_account(account: SendingAccount):
    return {
        "id": account.id, "type": account.account_type.value, "email": account.email,
        "display_name": account.display_name, "status": account.status.value,
        "config": account.config, "daily_limit": account.daily_limit,
        "hourly_limit": account.hourly_limit, "created_at": account.created_at,
    }

@router.get("")
def list_accounts(db: Session = Depends(get_db)):
    rows = db.scalars(select(SendingAccount).order_by(SendingAccount.created_at.desc())).all()
    return [public_account(row) for row in rows]

@router.post("/smtp/verify")
def smtp_verify(payload: SMTPVerify):
    ok, message = verify_smtp(
        payload.host, payload.port, payload.security,
        payload.username.strip(), payload.password
    )
    return {"ok": ok, "message": message}

@router.post("/smtp")
def add_smtp(payload: SMTPCreate, db: Session = Depends(get_db)):
    ok, message = verify_smtp(
        payload.host, payload.port, payload.security,
        payload.username.strip(), payload.password
    )
    if not ok:
        raise HTTPException(status_code=400, detail=f"SMTP verification failed: {message}")
    try:
        account = create_smtp_account(db, payload.model_dump())
        return public_account(account)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

@router.post("/{account_id}/disable")
def disable_account(account_id: str, db: Session = Depends(get_db)):
    account = db.get(SendingAccount, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Sending account not found")
    account.status = AccountStatus.DISABLED
    db.commit()
    return public_account(account)

@router.post("/{account_id}/enable")
def enable_account(account_id: str, db: Session = Depends(get_db)):
    account = db.get(SendingAccount, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Sending account not found")
    if not account.encrypted_credentials:
        raise HTTPException(status_code=409, detail="Reconnect this account before enabling it")
    account.status = AccountStatus.CONNECTED
    db.commit()
    return public_account(account)

@router.delete("/{account_id}", status_code=204)
def delete_account(account_id: str, db: Session = Depends(get_db)):
    account = db.get(SendingAccount, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Sending account not found")
    sent = db.scalar(select(func.count(CampaignRecipient.id)).where(CampaignRecipient.assigned_account_id == account_id)) or 0
    if sent:
        raise HTTPException(status_code=409, detail=f"This account has delivery history ({sent} message records). Disable it instead of deleting it.")
    db.delete(account)
    db.commit()

@router.get("/gmail/connect")
def gmail_connect(request: Request):
    if not settings.google_client_id or not settings.google_client_secret:
        raise HTTPException(status_code=503, detail="Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET first")
    try:
        state = make_oauth_state(request.cookies.get(settings.session_cookie_name, ""))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid email https://www.googleapis.com/auth/gmail.send",
        "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
        "state": state,
    }
    return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params))

@router.get("/gmail/callback")
async def gmail_callback(request: Request, code: str = Query(...), state: str = Query(...), db: Session = Depends(get_db)):
    if not validate_oauth_state(state, request.cookies.get(settings.session_cookie_name, "")):
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")
    async with httpx.AsyncClient(timeout=20) as client:
        token_response = await client.post("https://oauth2.googleapis.com/token", data={
            "code": code, "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "redirect_uri": settings.google_redirect_uri, "grant_type": "authorization_code",
        })
        if token_response.is_error:
            raise HTTPException(status_code=400, detail="Google token exchange failed")
        tokens = token_response.json()
        user_response = await client.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        if user_response.is_error:
            raise HTTPException(status_code=400, detail="Could not retrieve the Gmail account address")
        user = user_response.json()
    email = normalize_email(user["email"])
    existing = db.scalar(select(SendingAccount).where(SendingAccount.email == email))
    if existing and existing.account_type != AccountType.GMAIL:
        raise HTTPException(status_code=409, detail="This address is already registered as an SMTP account")
    # Google may omit refresh_token on subsequent consent flows. Preserve the
    # previously stored token rather than silently breaking future sends.
    previous_refresh_token = None
    if existing and existing.encrypted_credentials:
        try:
            previous_refresh_token = json.loads(decrypt_secret(existing.encrypted_credentials)).get("refresh_token")
        except (ValueError, TypeError, json.JSONDecodeError):
            previous_refresh_token = None
    refresh_token = tokens.get("refresh_token") or previous_refresh_token
    if not refresh_token:
        raise HTTPException(
            status_code=400,
            detail="Google did not return a refresh token. Revoke this app's Google access and reconnect with offline consent.",
        )
    credential_data = {
        "access_token": tokens.get("access_token"),
        "refresh_token": refresh_token,
        "token_type": tokens.get("token_type", "Bearer"),
        "expires_in": tokens.get("expires_in"),
        "scope": tokens.get("scope", ""),
    }
    if existing:
        existing.encrypted_credentials = encrypt_secret(json.dumps(credential_data))
        existing.status = AccountStatus.CONNECTED
        existing.config = {"oauth": True}
        db.commit()
    else:
        db.add(SendingAccount(
            account_type=AccountType.GMAIL, email=email, display_name=user.get("name", ""),
            status=AccountStatus.CONNECTED, config={"oauth": True},
            encrypted_credentials=encrypt_secret(json.dumps(credential_data)),
        ))
        db.commit()
    return RedirectResponse(settings.frontend_origin + "/app?connected=gmail")
