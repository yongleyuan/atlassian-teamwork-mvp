"""Application settings loaded from environment variables (spec §10.5).

Settings are validated at start-up. In ``production`` mode the app refuses
to boot with placeholder secrets, insecure cookies or a non-HTTPS base URL.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PLACEHOLDER_MARKERS = ("change-me", "replace-with", "placeholder")


class Settings(BaseSettings):
    # hide_input_in_errors: validation errors must never echo secret values into logs.
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    # --- runtime ---
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_format: Literal["text", "json"] = "text"
    app_base_url: str = "http://localhost:8000"
    frontend_origin: str = "http://localhost:3000"

    # --- database ---
    database_url: str = "postgresql+psycopg://teamwork_app:app@localhost:5432/teamwork"
    database_admin_url: str = "postgresql+psycopg://teamwork_admin:admin@localhost:5432/teamwork"

    # --- secrets ---
    session_secret: str = "dev-only-session-secret-not-for-production"  # noqa: S105 - rejected in prod
    token_encryption_key: str = ""

    # --- sessions ---
    session_ttl_hours: int = 168
    cookie_secure: bool = False
    email_verification_required: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""

    # --- rate limiting ---
    login_rate_limit_per_minute: int = 10
    api_rate_limit_per_minute: int = 300

    # --- Atlassian ---
    atlassian_client_id: str = ""
    atlassian_client_secret: str = ""
    atlassian_redirect_uri: str = "http://localhost:8000/api/integrations/jira/callback"

    # --- Google ---
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/integrations/google/callback"
    google_api_key: str = ""
    google_app_id: str = ""

    # --- AI ---
    llm_provider: Literal["extractive", "openai", "anthropic"] = "extractive"
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = ""
    llm_timeout_seconds: float = 60.0
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"  # anthropic only
    chat_rate_limit_per_minute: int = 20
    embedding_provider: Literal["hash", "openai"] = "hash"
    embedding_api_key: str = ""
    embedding_base_url: str = "https://api.openai.com/v1"
    embedding_model: str = "text-embedding-3-small"
    hash_embedding_dim: int = Field(default=512, ge=64, le=4096)

    # --- retrieval tuning (spec §5.6) ---
    chunk_size_chars: int = 2400  # ≈ 600 tokens
    chunk_overlap_chars: int = 300
    retrieval_keyword_k: int = 10
    retrieval_vector_k: int = 10
    retrieval_final_k: int = 8
    rrf_k: int = 60

    # --- telemetry ---
    telemetry_persist: bool = True  # store traces/spans per user for later review
    telemetry_retention_days: int = Field(default=14, ge=1, le=365)
    metrics_token: str = ""  # if set, /metrics requires "Authorization: Bearer <token>"

    # --- uploads ---
    max_upload_bytes: int = 10 * 1024 * 1024

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @model_validator(mode="after")
    def _check_production_safety(self) -> Settings:
        if not self.is_production:
            return self
        problems: list[str] = []
        for name in ("session_secret", "token_encryption_key"):
            value = getattr(self, name)
            if not value or any(m in value for m in PLACEHOLDER_MARKERS) or value.startswith("dev-only"):
                problems.append(f"{name.upper()} must be set to a real secret")
        if len(self.session_secret) < 32:
            problems.append("SESSION_SECRET must be at least 32 characters")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true in production")
        if not self.app_base_url.startswith("https://"):
            problems.append("APP_BASE_URL must use https:// in production")
        for name in ("atlassian_redirect_uri", "google_redirect_uri"):
            if not getattr(self, name).startswith("https://"):
                problems.append(f"{name.upper()} must use https:// in production")
        if problems:
            raise ValueError("Unsafe production configuration: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
