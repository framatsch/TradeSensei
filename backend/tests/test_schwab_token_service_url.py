"""Unit tests for the token-service URL safeguard and the related settings."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.brokers.schwab import token_service
from app.services.brokers.schwab.token_service import resolve_token_service_url, split_token_service_url, validate_token_service_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://tokens.example.com", "https://tokens.example.com"),
        ("https://tokens.example.com/", "https://tokens.example.com"),
        ("https://tokens.example.com:8443/base", "https://tokens.example.com:8443/base"),
        ("http://token-service.example.svc:8000", "http://token-service.example.svc:8000"),
        ("http://token-service.example.svc.cluster.local:8000", "http://token-service.example.svc.cluster.local:8000"),
        ("https://tokens.example.com/v1/schwab/apps/default", "https://tokens.example.com/v1/schwab/apps/default"),
        ("https://tokens.example.com/v1/schwab/apps/my-app-2/", "https://tokens.example.com/v1/schwab/apps/my-app-2"),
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
        "https://tokens.exa\x00mple.com",
        "https://tokens.exa\tmple.com",
        "https://tokens.exa mple.com",
        "https://tokens.example.com\nx",
        "https://tokens.example.com/pa th",
        "https://tokens.example.com\\@evil.example.org",
        "http://evil.example.com\\.svc",
        "https://tokens%2eexample.com",
        "https://tokens_x.example.com",
        "https://-tokens.example.com",
        "https://[::1%25eth0]",
        "https://\u202etokens.example.com",
        "https://tokens.example.com/v1/schwab",
        "https://tokens.example.com/v1/schwab/",
        "https://tokens.example.com/v1/schwab/apps",
        "https://tokens.example.com/v1/schwab/apps/",
        "https://tokens.example.com/v1/schwab/apps/default/access-token",
        "https://tokens.example.com/v1/schwab/apps/default/access-token/refresh",
        "https://tokens.example.com/v1/schwab/apps/default/status",
        "https://tokens.example.com/v1/schwab/apps/Default",
        "https://tokens.example.com/v1/schwab/apps/-app",
        "https://tokens.example.com/v1/schwab/apps/my_app",
        "https://tokens.example.com/v1/schwab/apps/" + "a" * 64,
        "https://tokens.example.com/v1/schwab/apps//default",
    ],
)
def test_validate_token_service_url_rejects(url: str) -> None:
    with pytest.raises(ValueError, match="schwab_token_service_url"):
        validate_token_service_url(url)


def test_validate_returns_normalised_url_without_userinfo_query_fragment() -> None:
    assert validate_token_service_url("  https://Tokens.Example.com:8443/base/  ") == "https://tokens.example.com:8443/base"
    assert validate_token_service_url("https://[::1]:8443") == "https://[::1]:8443"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://tokens.example.com", ("https://tokens.example.com", None)),
        ("https://tokens.example.com/", ("https://tokens.example.com", None)),
        ("https://tokens.example.com:8443/base", ("https://tokens.example.com:8443/base", None)),
        ("https://tokens.example.com/v1/schwab/apps/default", ("https://tokens.example.com", "default")),
        ("https://tokens.example.com/v1/schwab/apps/default/", ("https://tokens.example.com", "default")),
        ("  https://Tokens.Example.com:8443/base/v1/schwab/apps/app-1  ", ("https://tokens.example.com:8443/base", "app-1")),
        ("http://token-service.ns.svc:8000/v1/schwab/apps/" + "a" * 63, ("http://token-service.ns.svc:8000", "a" * 63)),
    ],
)
def test_split_token_service_url(url: str, expected: tuple[str, str | None]) -> None:
    assert split_token_service_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://tokens.example.com/v1/schwab/apps/default/access-token",
        "https://tokens.example.com/v1/schwab/status",
        "http://tokens.example.com/v1/schwab/apps/x",
    ],
)
def test_split_token_service_url_rejects(url: str) -> None:
    with pytest.raises(ValueError, match="schwab_token_service_url"):
        split_token_service_url(url)


def test_resolve_prefers_app_id_from_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_service.settings, "schwab_token_service_app_id", "setting-app")
    assert resolve_token_service_url("https://tokens.example.com/v1/schwab/apps/url-app") == ("https://tokens.example.com", "url-app")
    assert resolve_token_service_url("https://tokens.example.com") == ("https://tokens.example.com", "setting-app")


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
