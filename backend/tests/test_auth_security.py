import base64, hashlib
from fastapi.testclient import TestClient
from app.core.config import settings
from app.core.security import make_oauth_state, validate_oauth_state, issue_session, read_session
from app.main import app


def _hash(password: str) -> str:
    salt=b"auth-test-salt-123"
    rounds=600000
    digest=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,rounds)
    return "pbkdf2_sha256$%d$%s$%s"%(rounds,base64.urlsafe_b64encode(salt).decode(),base64.urlsafe_b64encode(digest).decode())


def test_owner_login_sets_http_only_session_and_csrf(monkeypatch):
    old_hash, old_secret = settings.admin_password_hash, settings.app_secret_key
    monkeypatch.setattr(settings,"admin_password_hash",_hash("a sufficiently long password"))
    monkeypatch.setattr(settings,"app_secret_key","a-test-secret-long-enough-for-cookie-signing")
    try:
        with TestClient(app) as client:
            result=client.post("/api/v1/auth/login",json={"password":"a sufficiently long password"})
            assert result.status_code==200
            assert client.get("/api/v1/auth/me").json()["authenticated"] is True
            cookies=result.headers.get_list("set-cookie")
            assert any("HttpOnly" in c and "doven_session" in c for c in cookies)
            assert any("doven_csrf" in c for c in cookies)
    finally:
        settings.admin_password_hash,settings.app_secret_key=old_hash,old_secret


def test_oauth_state_is_bound_to_owner_session(monkeypatch):
    old_secret=settings.app_secret_key
    monkeypatch.setattr(settings,"app_secret_key","oauth-test-secret-long-enough-for-state")
    try:
        state=make_oauth_state("owner-session-A")
        assert validate_oauth_state(state,"owner-session-A")
        assert not validate_oauth_state(state,"owner-session-B")
        assert not validate_oauth_state(state,"")
    finally:
        settings.app_secret_key=old_secret


def test_signed_session_rejects_tampering(monkeypatch):
    old_secret=settings.app_secret_key
    monkeypatch.setattr(settings,"app_secret_key","session-test-secret-long-enough")
    try:
        token=issue_session()
        assert read_session(token)
        assert not read_session(token+"x")
        assert not read_session("")
    finally:
        settings.app_secret_key=old_secret
