"""Unit tests for the token-service URL safeguard and the related settings."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.brokers.schwab.token_service import validate_token_service_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://tokens.example.com", "https://tokens.example.com"),
        ("https://tokens.example.com/", "https://tokens.example.com"),
        ("https://tokens.example.com:8443/base", "https://tokens.example.com:8443/base"),
        ("http://token-service.auth.svc:8000", "http://token-service.auth.svc:8000"),
        ("http://token-service.auth.svc.cluster.local:8000", "http://token-service.auth.svc.cluster.local:8000"),
    ],
)
def test_validate_token_service_url_accepts(url: str, expected: str) -> None:
    assert validate_token_service_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://tokens.example.com",
        "http://svc.example.com",
        "ftp://tokens.example.com",
        "tokens.example.com",
        "",
        "https://",
        "https://user:secret@tokens.example.com",
        "https://user@tokens.example.com",
        "https://tokens.example.com/?x=1",
        "https://tokens.example.com?",
        "https://tokens.example.com/#frag",
        "https://tokens.example.com:notaport",
    ],
)
def test_validate_token_service_url_rejects(url: str) -> None:
    with pytest.raises(ValueError, match="schwab_token_service_url"):
        validate_token_service_url(url)


def test_validation_error_does_not_echo_url() -> None:
    with pytest.raises(ValueError) as exc_info:
        validate_token_service_url("https://user:top-secret@tokens.example.com")
    assert "top-secret" not in str(exc_info.value)


def test_settings_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.schwab_token_service_app_id == "default"
    assert settings.schwab_token_service_timeout_seconds == 5
    assert settings.schwab_token_refresh_margin_seconds == 120


@pytest.mark.parametrize("margin", [300, 301, 1000, -1])
def test_settings_reject_margin_out_of_range(margin: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, schwab_token_refresh_margin_seconds=margin)


def test_settings_accept_margin_below_limit() -> None:
    assert Settings(_env_file=None, schwab_token_refresh_margin_seconds=299).schwab_token_refresh_margin_seconds == 299
