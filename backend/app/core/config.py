from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    app_name: str = "Doven Marketing"
    app_env: str = "development"
    admin_password_hash: str = ""
    session_cookie_name: str = "doven_session"
    session_cookie_secure: bool = False
    session_ttl_seconds: int = Field(default=43200, ge=300, le=604800)
    trusted_proxy_hops: int = Field(default=2, ge=1, le=5)
    trusted_hosts: str = "localhost,127.0.0.1"
    enable_docs: bool = True
    database_url: str = "sqlite:///./dev.db"
    redis_url: str = "redis://localhost:6379/0"
    frontend_origin: str = "http://localhost:5173"
    app_public_url: str = "http://localhost:8000"
    default_account_daily_limit: int = Field(default=100, ge=1)
    default_account_hourly_limit: int = Field(default=20, ge=1)
    send_interval_seconds: float = Field(default=2.0, ge=0)
    deliverability_feedback_window_days: int = Field(default=30, ge=1, le=180)
    credential_encryption_key: str = ""
    app_secret_key: str = ""
    provider_webhook_token: str = ""
    integration_event_token: str = ""
    hard_bounce_suppression_enabled: bool = True
    soft_bounce_retry_limit: int = Field(default=0, ge=0, le=5)
    reputation_bounce_threshold: float = Field(default=0.05, ge=0, le=1)
    reputation_complaint_threshold: float = Field(default=0.001, ge=0, le=1)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/v1/accounts/gmail/callback"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("database_url")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        """Hosts such as Render hand out postgres:// or postgresql:// URLs; this app uses the psycopg 3 driver."""
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix):]
        return value

    @model_validator(mode="after")
    def validate_production_settings(self):
        if self.app_env.lower() in {"production", "prod"}:
            missing = []
            if len(self.app_secret_key) < 32:
                missing.append("APP_SECRET_KEY (at least 32 characters)")
            if not self.credential_encryption_key:
                missing.append("CREDENTIAL_ENCRYPTION_KEY")
            else:
                try:
                    from cryptography.fernet import Fernet
                    Fernet(self.credential_encryption_key.encode())
                except (ValueError, TypeError):
                    missing.append("CREDENTIAL_ENCRYPTION_KEY (must be a valid Fernet key)")
            if not self.admin_password_hash.startswith("pbkdf2_sha256$"):
                missing.append("ADMIN_PASSWORD_HASH (PBKDF2 hash; generate with scripts/hash_password.py)")
            if not self.session_cookie_secure:
                missing.append("SESSION_COOKIE_SECURE=true")
            if self.database_url.startswith("sqlite"):
                missing.append("DATABASE_URL (use PostgreSQL in production)")
            if not self.frontend_origin.startswith("https://"):
                missing.append("FRONTEND_ORIGIN (must use HTTPS in production)")
            if not self.app_public_url.startswith("https://"):
                missing.append("APP_PUBLIC_URL (must use HTTPS in production)")
            if not self.trusted_hosts.strip():
                missing.append("TRUSTED_HOSTS")
            if missing:
                raise ValueError("Unsafe production configuration: " + "; ".join(missing))
        return self

settings = Settings()
