from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Central, typed application configuration.
    Values are read from environment variables / a .env file.
    Never hardcode secrets here — this class only defines shape + defaults.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # App
    app_name: str = "legal-chatbot-api"
    app_env: str = "development"
    debug: bool = True

    # Database
    database_url: str

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Auth / JWT
    jwt_secret_key: str
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    # File uploads
    max_upload_size_mb: int = 20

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

    # Google sign-in: comma-separated OAuth client IDs (web, android, ios)
    # from Google Cloud Console. Empty = Google sign-in disabled.
    google_client_ids: str = ""

    @property
    def google_client_ids_list(self) -> list[str]:
        return [c.strip() for c in self.google_client_ids.split(",") if c.strip()]

    # CORS: comma-separated list of allowed frontend origins.
    # "*" (default) is fine for development; set real domains in production,
    # e.g. CORS_ORIGINS=https://myapp.com,https://www.myapp.com
    cors_origins: str = "*"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",")]


@lru_cache
def get_settings() -> Settings:
    """
    Cached settings instance. Import and call get_settings() anywhere
    you need config instead of instantiating Settings() directly —
    this avoids re-reading .env on every call and makes testing easier
    (you can override the cache in tests).
    """
    return Settings()
