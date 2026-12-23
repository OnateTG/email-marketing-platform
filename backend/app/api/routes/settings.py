from fastapi import APIRouter
from app.core.config import settings

router=APIRouter(prefix="/settings")
@router.get("")
def get_settings():
    return {
      "app_name": settings.app_name,
      "environment": settings.app_env,
      "public_url_configured": settings.app_public_url.startswith("https://"),
      "frontend_origin_configured": bool(settings.frontend_origin),
      "trusted_hosts_configured": bool(settings.trusted_hosts.strip()),
      "gmail_oauth_configured": bool(settings.google_client_id and settings.google_client_secret and settings.google_redirect_uri),
      "webhook_token_configured": bool(settings.provider_webhook_token),
      "encryption_key_configured": bool(settings.credential_encryption_key),
      "session_auth_configured": bool(settings.admin_password_hash),
      "session_ttl_seconds": settings.session_ttl_seconds,
      "database_kind": "postgresql" if settings.database_url.startswith("postgresql") else "sqlite/development",
    }
