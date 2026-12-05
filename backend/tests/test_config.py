"""Unit tests for settings validation (spec §10.5 / §10.7)."""

import pytest
from pydantic import ValidationError

from app.config import Settings

GOOD_PROD = dict(
    app_env="production",
    session_secret="x" * 48,
    token_encryption_key="0IkWY0yDQ6tN6rkwQ1C1n1Pt7Hk4Sg0Ihj8UuAvP9Rk=",
    cookie_secure=True,
    app_base_url="https://app.example.com",
    atlassian_redirect_uri="https://app.example.com/api/integrations/jira/callback",
    google_redirect_uri="https://app.example.com/api/integrations/google/callback",
)


def test_development_defaults_load():
    s = Settings(_env_file=None)
    assert s.app_env == "development"
    assert not s.is_production
    assert s.llm_provider == "extractive"
    assert s.embedding_provider == "hash"


def test_valid_production_config_is_accepted():
    s = Settings(_env_file=None, **GOOD_PROD)
    assert s.is_production


@pytest.mark.parametrize(
    "override, message",
    [
        ({"session_secret": "replace-with-random-48-bytes-xxxxxxxxxxxxxxxxxxxx"}, "SESSION_SECRET"),
        ({"session_secret": "short"}, "at least 32"),
        ({"token_encryption_key": ""}, "TOKEN_ENCRYPTION_KEY"),
        ({"token_encryption_key": "replace-with-fernet-key"}, "TOKEN_ENCRYPTION_KEY"),
        ({"cookie_secure": False}, "COOKIE_SECURE"),
        ({"app_base_url": "http://app.example.com"}, "APP_BASE_URL"),
        ({"atlassian_redirect_uri": "http://localhost:8000/cb"}, "ATLASSIAN_REDIRECT_URI"),
        ({"google_redirect_uri": "http://localhost:8000/cb"}, "GOOGLE_REDIRECT_URI"),
    ],
)
def test_unsafe_production_config_is_rejected(override, message):
    with pytest.raises(ValidationError, match=message):
        Settings(_env_file=None, **{**GOOD_PROD, **override})


def test_unknown_llm_provider_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_provider="nonexistent")


def test_validation_error_does_not_echo_secrets():
    with pytest.raises(ValidationError) as info:
        Settings(
            _env_file=None, **{**GOOD_PROD, "cookie_secure": False, "session_secret": "S3CRET-" + "z" * 40}
        )
    assert "S3CRET" not in str(info.value)
