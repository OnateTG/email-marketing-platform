import os
import hmac
import secrets
import uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import inspect, text
from app.api.router import api_router
from app.core.config import settings
from app.core.database import Base, engine
from app.workers.queue import redis_connection
from app.core.security import read_session
import app.models.entities  # noqa: F401


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Development convenience only. Production schema changes are managed by Alembic.
    if settings.app_env.lower() not in {"production", "prod"}:
        Base.metadata.create_all(bind=engine)
        inspector = inspect(engine)
        if "contacts" in inspector.get_table_names():
            columns = {c["name"] for c in inspector.get_columns("contacts")}
            if "subscription_status" not in columns:
                with engine.begin() as conn:
                    conn.execute(text("ALTER TABLE contacts ADD COLUMN subscription_status VARCHAR(30) NOT NULL DEFAULT 'pending'"))
                    conn.execute(text("UPDATE contacts SET subscription_status = 'subscribed' WHERE consent_status = 'subscribed' AND NOT EXISTS (SELECT 1 FROM suppressions WHERE suppressions.email = contacts.email)"))
                    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_contacts_subscription_status ON contacts (subscription_status)"))
        inspector = inspect(engine)
        if "campaigns" in inspector.get_table_names():
            campaign_columns = {c["name"] for c in inspector.get_columns("campaigns")}
            if "recipients_prepared_at" not in campaign_columns:
                column_type = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "DATETIME"
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE campaigns ADD COLUMN recipients_prepared_at {column_type} NULL"))
        if "campaign_recipients" in inspector.get_table_names():
            recipient_columns = {c["name"] for c in inspector.get_columns("campaign_recipients")}
            if "claimed_at" not in recipient_columns:
                column_type = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "DATETIME"
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE campaign_recipients ADD COLUMN claimed_at {column_type} NULL"))
        with engine.begin() as conn:
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_campaign_recipient_campaign_status ON campaign_recipients (campaign_id, status)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_campaign_recipient_account_status_sent ON campaign_recipients (assigned_account_id, status, sent_at)"))
        if engine.dialect.name == "postgresql":
            with engine.begin() as conn:
                conn.execute(text("ALTER TYPE recipientstatus ADD VALUE IF NOT EXISTS 'UNKNOWN'"))
    yield


production = settings.app_env.lower() in {"production", "prod"}
app = FastAPI(
    title=settings.app_name,
    version="0.11.2",
    lifespan=lifespan,
    docs_url="/docs" if settings.enable_docs and not production else None,
    redoc_url="/redoc" if settings.enable_docs and not production else None,
    openapi_url="/openapi.json" if settings.enable_docs and not production else None,
)

hosts = [host.strip() for host in settings.trusted_hosts.split(",") if host.strip()]
if production and hosts:
    class _HostCheckExceptHealth(TrustedHostMiddleware):
        """Platform health checkers (Render, Docker) call the container by its internal IP, so the Host header
        is not our domain. The liveness endpoint exposes nothing, so it alone skips the host check."""
        async def __call__(self, scope, receive, send):
            if scope["type"] == "http" and scope.get("path") == "/api/v1/health":
                return await self.app(scope, receive, send)
            return await super().__call__(scope, receive, send)
    app.add_middleware(_HostCheckExceptHealth, allowed_hosts=hosts)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-CSRF-Token"],
)

PUBLIC_API_PREFIXES = ("/api/v1/unsubscribe/", "/api/v1/analytics/track/open/", "/api/v1/analytics/track/click/")
PUBLIC_API_EXACT = ("/api/v1/health", "/api/v1/health/ready", "/api/v1/auth/login", "/api/v1/accounts/gmail/callback", "/api/v1/analytics/events/provider")
CSRF_EXEMPT = ("/api/v1/auth/login", "/api/v1/accounts/gmail/callback")
INTEGRATION_EVENT_PATH = "/api/v1/automations/events"

@app.middleware("http")
async def security_and_access_middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    path = request.url.path
    if settings.admin_password_hash and path.startswith("/api/v1/") and not path.startswith(PUBLIC_API_PREFIXES) and path not in PUBLIC_API_EXACT and path != INTEGRATION_EVENT_PATH:
        session = request.cookies.get(settings.session_cookie_name, "")
        if not read_session(session):
            return JSONResponse({"detail": "Authentication required", "request_id": request_id}, status_code=401)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and path not in CSRF_EXEMPT:
            cookie_token = request.cookies.get("doven_csrf", "")
            header_token = request.headers.get("x-csrf-token", "")
            if not cookie_token or not header_token or not hmac.compare_digest(cookie_token, header_token):
                return JSONResponse({"detail": "CSRF validation failed", "request_id": request_id}, status_code=403)
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response

app.include_router(api_router, prefix="/api/v1")

STATIC_DIR = os.environ.get("STATIC_DIR", "")
if STATIC_DIR and os.path.isfile(os.path.join(STATIC_DIR, "index.html")):
    # All-in-one deployment (free hosting): this process also serves the built React app.
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles
    _static_root = os.path.realpath(STATIC_DIR)
    if os.path.isdir(os.path.join(_static_root, "assets")):
        app.mount("/assets", StaticFiles(directory=os.path.join(_static_root, "assets")), name="assets")
    _CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404, "Not found")
        if full_path == "" and os.path.isfile(os.path.join(_static_root, "home.html")):
            # Public landing page at "/"; the dashboard (index.html) is served at /app and any other route.
            return FileResponse(os.path.join(_static_root, "home.html"), headers={"Content-Security-Policy": _CSP})
        candidate = os.path.realpath(os.path.join(_static_root, full_path))
        target = candidate if candidate.startswith(_static_root + os.sep) and os.path.isfile(candidate) else os.path.join(_static_root, "index.html")
        return FileResponse(target, headers={"Content-Security-Policy": _CSP})
else:
    @app.get("/")
    def root():
        return {"name": settings.app_name, "status": "running", "version": "0.11.2"}