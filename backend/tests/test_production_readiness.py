from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.core.config import settings


def test_liveness_is_public_and_has_security_headers():
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.headers.get("x-request-id")
    assert response.headers["x-content-type-options"] == "nosniff"


def test_owner_session_gate_protects_application_routes(monkeypatch):
    import base64, hashlib
    from app.core.config import settings
    password = "correct horse battery staple"
    salt = b"test-salt-123456"
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)
    encoded = "pbkdf2_sha256$600000$%s$%s" % (base64.urlsafe_b64encode(salt).decode(), base64.urlsafe_b64encode(digest).decode())
    old_hash, old_secret = settings.admin_password_hash, settings.app_secret_key
    settings.admin_password_hash = encoded
    settings.app_secret_key = "test-secret-key-long-enough-for-sessions"
    try:
        with TestClient(app) as client:
            denied = client.get("/api/v1/accounts")
            login = client.post("/api/v1/auth/login", json={"password": password})
            allowed = client.get("/api/v1/accounts")
            assert denied.status_code == 401
            assert login.status_code == 200
            assert allowed.status_code == 200
            bad_csrf = client.post("/api/v1/pools", json={"name":"blocked"})
            assert bad_csrf.status_code == 403
    finally:
        settings.admin_password_hash, settings.app_secret_key = old_hash, old_secret


def test_readiness_reports_unavailable_dependencies():
    with TestClient(app) as client:
        with patch("app.api.routes.health.engine.connect", side_effect=RuntimeError("db down")), \
             patch("app.api.routes.health.redis_connection.ping", side_effect=RuntimeError("redis down")):
            response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"] == {"database": "unavailable", "redis": "unavailable"}


def test_production_settings_reject_missing_secrets():
    from pydantic import ValidationError
    from app.core.config import Settings
    try:
        Settings(app_env="production", database_url="postgresql://user:pass@localhost/db")
    except ValidationError as exc:
        assert "APP_SECRET_KEY" in str(exc)
        assert "ADMIN_PASSWORD_HASH" in str(exc)
    else:
        raise AssertionError("Unsafe production settings were accepted")
