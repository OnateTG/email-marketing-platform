import hmac
from cryptography.fernet import Fernet, InvalidToken
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from app.core.config import settings

def _fernet():
    if not settings.credential_encryption_key:
        raise RuntimeError("Configure CREDENTIAL_ENCRYPTION_KEY before storing credentials")
    return Fernet(settings.credential_encryption_key.encode())

def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()

def decrypt_secret(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("Credential decryption failed; verify the configured key") from exc

def _state_serializer():
    if not settings.app_secret_key:
        raise RuntimeError("Configure APP_SECRET_KEY before starting Gmail OAuth")
    return URLSafeTimedSerializer(settings.app_secret_key, salt="gmail-oauth-state")

def make_oauth_state(session_token: str) -> str:
    import hashlib
    binding = hashlib.sha256(session_token.encode()).hexdigest()
    return _state_serializer().dumps({"purpose": "gmail-connect", "session": binding})

def validate_oauth_state(state: str, session_token: str) -> bool:
    try:
        payload = _state_serializer().loads(state, max_age=600)
        import hashlib
        expected = hashlib.sha256(session_token.encode()).hexdigest()
        return payload.get("purpose") == "gmail-connect" and bool(session_token) and hmac.compare_digest(payload.get("session", ""), expected)
    except (BadSignature, SignatureExpired):
        return False


def make_unsubscribe_token(email: str) -> str:
    if not settings.app_secret_key:
        raise RuntimeError("Configure APP_SECRET_KEY before sending campaigns")
    serializer = URLSafeTimedSerializer(settings.app_secret_key, salt="doven-unsubscribe")
    return serializer.dumps({"email": email.strip().lower(), "purpose": "unsubscribe"})


def read_unsubscribe_token(token: str) -> str | None:
    if not settings.app_secret_key:
        return None
    serializer = URLSafeTimedSerializer(settings.app_secret_key, salt="doven-unsubscribe")
    try:
        payload = serializer.loads(token, max_age=315360000)
        if payload.get("purpose") != "unsubscribe":
            return None
        email = payload.get("email")
        return email if isinstance(email, str) and "@" in email else None
    except (BadSignature, SignatureExpired):
        return None


def _session_serializer():
    if not settings.app_secret_key:
        raise RuntimeError("Configure APP_SECRET_KEY before issuing login sessions")
    return URLSafeTimedSerializer(settings.app_secret_key, salt="doven-owner-session")

def _password_version() -> str:
    """Changing ADMIN_PASSWORD_HASH invalidates every existing session."""
    import hashlib
    return hashlib.sha256(settings.admin_password_hash.encode()).hexdigest()[:16]

def _revocation_key(nonce: str) -> str:
    return f"doven:revoked-session:{nonce}"

def issue_session() -> str:
    import secrets
    return _session_serializer().dumps({"purpose": "owner-session", "nonce": secrets.token_urlsafe(24),
                                        "pwv": _password_version()})

def _read_payload(token: str):
    if not token:
        return None
    try:
        payload = _session_serializer().loads(token, max_age=settings.session_ttl_seconds)
    except (BadSignature, SignatureExpired):
        return None
    if payload.get("purpose") != "owner-session" or not payload.get("nonce"):
        return None
    if not hmac.compare_digest(str(payload.get("pwv", "")), _password_version()):
        return None
    return payload

def read_session(token: str) -> bool:
    payload = _read_payload(token)
    if not payload:
        return False
    try:  # a Redis outage must not lock the owner out; revocation then degrades to cookie expiry
        from app.workers.queue import redis_connection
        if redis_connection.exists(_revocation_key(payload["nonce"])):
            return False
    except Exception:
        pass
    return True

def revoke_session(token: str) -> None:
    payload = _read_payload(token)
    if not payload:
        return
    try:
        from app.workers.queue import redis_connection
        redis_connection.set(_revocation_key(payload["nonce"]), "1", ex=settings.session_ttl_seconds)
    except Exception:
        pass


# --- login throttling (the nginx rate limit does not exist on hosts like Render) ---
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_FAILURES_PER_IP = 5
LOGIN_MAX_FAILURES_GLOBAL = 40  # backstop in case the client address can be spoofed through proxy headers


def client_ip(request) -> str:
    """Client address for throttling. X-Forwarded-For can be forged by the visitor, so only the entry added
    by our own proxies counts: with TRUSTED_PROXY_HOPS=2 (platform load balancer + the frontend nginx, the
    Render/Compose layout) that is the second entry from the right. Anything the visitor prepends is ignored."""
    peer = request.client.host if request.client else "unknown"
    parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if not parts:
        return peer
    hops = settings.trusted_proxy_hops
    return parts[-hops] if len(parts) >= hops else parts[0]


def _login_keys(ip: str):
    return f"doven:loginfail:ip:{ip}", "doven:loginfail:global"


def login_blocked(ip: str) -> bool:
    try:
        from app.workers.queue import redis_connection
        ip_key, global_key = _login_keys(ip)
        return int(redis_connection.get(ip_key) or 0) >= LOGIN_MAX_FAILURES_PER_IP or \
            int(redis_connection.get(global_key) or 0) >= LOGIN_MAX_FAILURES_GLOBAL
    except Exception:  # Redis outage must not lock the owner out
        return False


def record_login_failure(ip: str) -> None:
    try:
        from app.workers.queue import redis_connection
        for key in _login_keys(ip):
            if redis_connection.incr(key) == 1:
                redis_connection.expire(key, LOGIN_WINDOW_SECONDS)
    except Exception:
        pass


def clear_login_failures(ip: str) -> None:
    try:
        from app.workers.queue import redis_connection
        redis_connection.delete(_login_keys(ip)[0])
    except Exception:
        pass
