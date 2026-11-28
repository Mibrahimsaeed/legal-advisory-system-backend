import hashlib
import hmac
import warnings
from functools import lru_cache
from typing import Literal
from urllib.parse import parse_qsl, urlencode

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Values copied from .env.example / docs that must never protect a real deployment.
_PLACEHOLDER_SECRETS = {
    "change-this-to-a-long-random-secret",
    "changeme",
    "secret",
    "test-secret-key-not-for-production",
}
MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    """
    Central, typed application configuration.
    Values are read from environment variables / a .env file.
    Never hardcode secrets here — this class only defines shape + defaults.

    Defaults are the SAFE (production) choice: a deployment that forgets to set
    APP_ENV / DEBUG gets hidden docs, no stack traces and no SQL logging.
    Local development sets APP_ENV=development and DEBUG=true in .env.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # App
    app_name: str = "legal-chatbot-api"
    app_env: str = "production"
    debug: bool = False

    # Database
    database_url: str
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # Auth / JWT
    jwt_secret_key: str
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    # Key for hashing one-time codes and anonymising users in the admin dashboard.
    # Optional: when unset it is derived from JWT_SECRET_KEY, so the two never share a key.
    code_hmac_key: str | None = None
    # bcrypt work factor. 12 in production; the test suite lowers it for speed.
    bcrypt_rounds: int = Field(default=12, ge=4, le=16)

    # File uploads
    max_upload_size_mb: int = 20
    storage_dir: str = "storage/documents"

    # OCR for pictures and scanned PDF pages (Tesseract; installed in the Docker image).
    # Languages are Tesseract codes joined with "+", e.g. "eng" or "eng+urd".
    ocr_languages: str = "eng"
    ocr_max_pages: int = Field(default=10, ge=1, le=100)  # scanned pages read per PDF (slow on small servers)
    tesseract_cmd: str = ""  # path to the tesseract program; empty = find it on PATH

    # Case law data (the team's PakistanLawSite export). Put .json, .jsonl or
    # .csv files in this folder. If it is empty, case law requests answer
    # "not available" (cases are never invented).
    case_law_data_dir: str = "data/case_law"

    # Email (password reset). Leave SMTP_* empty in development: the code is
    # then printed in the backend terminal instead of being emailed.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    email_from: str | None = None
    password_reset_code_minutes: int = 15  # also used for signup and email-change codes

    # Brevo (https://www.brevo.com) sends email over HTTPS, which works on hosts
    # that block SMTP (e.g. Render's free plan). When set, it is used instead of
    # SMTP. EMAIL_FROM must then be a sender address verified in Brevo.
    brevo_api_key: str | None = None

    # New accounts must confirm their email with a 6-digit code before they can
    # log in. Set to false to skip this (e.g. a demo with no email set up).
    email_verification_required: bool = True

    # Demo checkout activates a paid plan without charging anyone. Off by
    # default: with no payment gateway, leaving it on lets anyone upgrade free.
    billing_demo_mode: bool = False

    # Per-IP / per-account request limits on login, sign-up, codes, chat and uploads.
    rate_limit_enabled: bool = True

    # Google sign-in: comma-separated OAuth client IDs (web, android, ios)
    # from Google Cloud Console. Empty = Google sign-in disabled.
    google_client_ids: str = ""

    # CORS: comma-separated list of allowed frontend origins.
    # "*" is only accepted in development.
    cors_origins: str = ""

    # ------------------------------------------------------------------ derived

    @property
    def is_development(self) -> bool:
        return self.app_env == "development"

    @property
    def google_client_ids_list(self) -> list[str]:
        return [c.strip() for c in self.google_client_ids.split(",") if c.strip()]

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def code_key(self) -> bytes:
        """HMAC key for one-time codes and anonymised user labels."""
        if self.code_hmac_key:
            return self.code_hmac_key.encode()
        return hmac.new(self.jwt_secret_key.encode(), b"one-time-codes", hashlib.sha256).digest()

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    # --------------------------------------------------------------- validation

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, url: str) -> str:
        """Render / Heroku hand out postgres:// URLs; the app needs the asyncpg driver."""
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+asyncpg://" + url[len(prefix):]
                break
        if not url.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "DATABASE_URL must be a PostgreSQL URL, e.g. "
                "postgresql+asyncpg://postgres:postgres@localhost:5432/legal_chatbot (PostgreSQL is the only database)"
            )
        # Hosted databases (Render, Neon, Supabase) hand out libpq-style options.
        # asyncpg spells sslmode=require as ssl=require and has no channel_binding
        # option (it would fail to connect), so that one is dropped; TLS stays on.
        base, _, query = url.partition("?")
        if not query:
            return url
        options = [
            ("ssl" if key == "sslmode" else key, value)
            for key, value in parse_qsl(query, keep_blank_values=True)
            if key != "channel_binding"
        ]
        return f"{base}?{urlencode(options)}" if options else base

    @model_validator(mode="after")
    def _safe_for_environment(self) -> "Settings":
        problems = []
        secret = self.jwt_secret_key
        if len(secret) < MIN_SECRET_LENGTH or secret in _PLACEHOLDER_SECRETS:
            problems.append(
                f"JWT_SECRET_KEY must be a random value of at least {MIN_SECRET_LENGTH} characters "
                "(generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\")"
            )
        if "*" in self.cors_origins_list:
            problems.append("CORS_ORIGINS='*' is only allowed in development; list the real frontend origins")

        if problems:
            if self.is_development:
                for p in problems:
                    warnings.warn(f"[development only] {p}", stacklevel=2)
            else:
                raise ValueError("Unsafe configuration for APP_ENV=" + self.app_env + ": " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    """
    Cached settings instance. Import and call get_settings() anywhere
    you need config instead of instantiating Settings() directly —
    this avoids re-reading .env on every call and makes testing easier
    (you can override the cache in tests).
    """
    return Settings()
