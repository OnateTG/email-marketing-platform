import pytest
from app.services.accounts import normalize_email, verify_smtp

def test_normalize_email():
    assert normalize_email("News <NEWS@Example.com>") == "news@example.com"

def test_reject_invalid_email():
    with pytest.raises(ValueError):
        normalize_email("not-an-email")

def test_refuse_plaintext_smtp_authentication():
    ok, message = verify_smtp("smtp.example.com", 25, "none", "user@example.com", "secret")
    assert not ok
    assert "unencrypted" in message


def test_plaintext_smtp_without_auth_is_allowed(monkeypatch):
    import app.services.accounts as accounts

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            self.logged_in = False
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def ehlo(self):
            return 250, b"ok"
        def login(self, username, password):
            self.logged_in = True

    monkeypatch.setattr(accounts.smtplib, "SMTP", FakeSMTP)
    ok, message = accounts.verify_smtp("mail.example.com", 25, "none", "", "")
    assert ok
    assert "succeeded" in message


def test_create_smtp_account_preserves_no_auth_configuration(monkeypatch):
    import json
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool
    from cryptography.fernet import Fernet
    from app.core.config import settings
    from app.core.database import Base
    from app.core.security import decrypt_secret
    from app.models.entities import SendingAccount
    from app.services.accounts import create_smtp_account

    monkeypatch.setattr(settings, "credential_encryption_key", Fernet.generate_key().decode())
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            account = create_smtp_account(db, {
                "email": "relay@example.com", "host": "relay.example.com", "port": 25,
                "security": "none", "username": "", "password": "", "display_name": "Relay",
            })
            assert account.config["username"] == ""
            assert json.loads(decrypt_secret(account.encrypted_credentials))["password"] == ""
    finally:
        engine.dispose()


def test_gmail_reconnect_preserves_existing_refresh_token(monkeypatch):
    import asyncio
    import json
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool
    from cryptography.fernet import Fernet
    from app.core.config import settings
    from app.core.database import Base
    from app.core.security import decrypt_secret, encrypt_secret
    from app.api.routes import accounts as account_routes
    from app.models.entities import AccountStatus, AccountType, SendingAccount

    monkeypatch.setattr(settings, "credential_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "google_client_id", "client-id")
    monkeypatch.setattr(settings, "google_client_secret", "client-secret")
    monkeypatch.setattr(settings, "google_redirect_uri", "http://localhost/callback")
    monkeypatch.setattr(settings, "frontend_origin", "http://localhost:5173")
    monkeypatch.setattr(account_routes, "validate_oauth_state", lambda state, session: True)

    class Response:
        is_error = False
        def __init__(self, payload): self.payload = payload
        def json(self): return self.payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def post(self, *args, **kwargs): return Response({"access_token": "new-access"})
        async def get(self, *args, **kwargs): return Response({"email": "owner@example.com", "name": "Owner"})

    monkeypatch.setattr(account_routes.httpx, "AsyncClient", FakeAsyncClient)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            db.add(SendingAccount(
                account_type=AccountType.GMAIL, email="owner@example.com",
                status=AccountStatus.CONNECTED, config={"oauth": True},
                encrypted_credentials=encrypt_secret(json.dumps({
                    "access_token": "old-access", "refresh_token": "keep-refresh",
                })),
            ))
            db.commit()
            from starlette.requests import Request
            request = Request({"type": "http", "method": "GET", "path": "/api/v1/accounts/gmail/callback",
                               "headers": [], "query_string": b"", "server": ("test", 80),
                               "client": ("test", 1234), "scheme": "http"})
            request._cookies = {"doven_session": "authenticated-test-session"}
            asyncio.run(account_routes.gmail_callback(request, "auth-code", "valid-state", db))
            saved = db.scalar(select(SendingAccount).where(SendingAccount.email == "owner@example.com"))
            credentials = json.loads(decrypt_secret(saved.encrypted_credentials))
            assert credentials["access_token"] == "new-access"
            assert credentials["refresh_token"] == "keep-refresh"
    finally:
        engine.dispose()
