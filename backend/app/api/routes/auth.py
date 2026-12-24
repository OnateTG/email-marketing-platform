"""Single-owner login endpoints. Passwords are verified against a PBKDF2 hash."""
import base64, hashlib, hmac, secrets
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from app.core.config import settings
from app.core.security import issue_session, read_session, revoke_session, client_ip, login_blocked, record_login_failure, clear_login_failures

router = APIRouter(prefix="/auth")

class LoginPayload(BaseModel):
    password: str = Field(min_length=1, max_length=1024)

def _verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, rounds, salt, expected = encoded.split("$", 3)
        if scheme != "pbkdf2_sha256": return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.urlsafe_b64decode(salt), int(rounds))
        return hmac.compare_digest(base64.urlsafe_b64encode(actual).decode(), expected)
    except (ValueError, TypeError):
        return False

@router.post("/login")
def login(payload: LoginPayload, request: Request, response: Response):
    if not settings.admin_password_hash:
        raise HTTPException(503, "Configure ADMIN_PASSWORD_HASH before enabling owner login")
    ip = client_ip(request)
    if login_blocked(ip):
        raise HTTPException(429, "Too many failed login attempts. Try again in 15 minutes.")
    if not _verify_password(payload.password, settings.admin_password_hash):
        record_login_failure(ip)
        raise HTTPException(401, "Invalid password")
    clear_login_failures(ip)
    session = issue_session()
    csrf = secrets.token_urlsafe(32)
    response.set_cookie(settings.session_cookie_name, session, httponly=True, secure=settings.session_cookie_secure,
                        samesite="lax", max_age=settings.session_ttl_seconds, path="/")
    response.set_cookie("doven_csrf", csrf, httponly=False, secure=settings.session_cookie_secure,
                        samesite="lax", max_age=settings.session_ttl_seconds, path="/")
    return {"authenticated": True, "csrf_token": csrf}

@router.post("/logout")
def logout(request: Request, response: Response):
    revoke_session(request.cookies.get(settings.session_cookie_name, ""))
    response.delete_cookie(settings.session_cookie_name, path="/", secure=settings.session_cookie_secure, httponly=True, samesite="lax")
    response.delete_cookie("doven_csrf", path="/", secure=settings.session_cookie_secure, samesite="lax")
    return {"authenticated": False}

@router.get("/me")
def me(request: Request):
    token = request.cookies.get(settings.session_cookie_name, "")
    if not read_session(token): raise HTTPException(401, "Authentication required")
    return {"authenticated": True}
