# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Application settings loaded from environment variables via pydantic-settings."""

from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.constants import SCHWAB_TOKEN_SERVICE_MIN_LIFETIME_SECONDS


class Settings(BaseSettings):
    MCP_ENABLED: bool = False
    """Central configuration object.

    All values are read from environment variables (case-insensitive).
    A `.env` file in the working directory is automatically loaded when
    present (useful for local development).

    Attributes:
        database_url: Async SQLAlchemy connection URL
            (``postgresql+asyncpg://...``).
        secret_key: Signing key for JWT tokens. Must be at least 32
            characters long.
        environment: Runtime environment — ``development`` or
            ``production``.
        log_level: Python logging level string.
        cors_origins: List of allowed CORS origins.
        google_client_id: Google OAuth 2.0 client ID.
        google_client_secret: Google OAuth 2.0 client secret.
        google_redirect_uri: Absolute URL that Google redirects to after
            user consent. Must be registered in the Google Cloud Console.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        enable_decoding=False,
        extra="ignore",
    )

    database_url: str | None = None
    db_user: str | None = None
    db_password: str | None = None
    db_host: str = "db"
    db_port: int = 5432
    db_name: str = "tradesensei"

    @property
    def async_database_url(self) -> str:
        """Return the async database URL, either from ``database_url`` or parts.

        If ``database_url`` is explicitly set, it is returned. Otherwise,
        the URL is constructed from ``db_user``, ``db_password``, etc.
        using the ``postgresql+asyncpg`` driver.

        Returns:
            A full SQLAlchemy async connection string.

        Raises:
            ValueError: If neither ``database_url`` nor all required
                DB parts (user, password) are provided.
        """
        if self.database_url:
            return self.database_url

        if not self.db_user or not self.db_password:
            raise ValueError("Either DATABASE_URL or both DB_USER and DB_PASSWORD must be configured.")

        return f"postgresql+asyncpg://{self.db_user}:{self.db_password}@{self.db_host}:{self.db_port}/{self.db_name}"

    secret_key: str
    environment: str = "development"

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key(cls, value: str) -> str:
        """Ensure secret_key is at least 32 characters long.

        Args:
            value: Raw secret_key string from env var.

        Returns:
            Validated secret_key string.

        Raises:
            ValueError: If the value is shorter than 32 characters.
        """
        if len(value) < 32:
            raise ValueError("secret_key must be at least 32 characters long")
        return value

    log_level: str = "INFO"
    uvicorn_reloader_logs: bool = True
    cors_origins: list[str] = ["http://localhost:3000"]
    ibkr_flex_token: str | None = None

    # Frontend
    frontend_url: str = "http://localhost:3000"

    # Google OAuth
    google_client_id: str | None = None
    google_client_secret: str | None = None
    google_redirect_uri: str = "http://localhost:8000/api/v1/auth/google/callback"

    # Local auth
    local_auth_disabled: bool = False
    """Set to True to hide the username/password form in the UI.
    Requires at least one external provider (Google or OIDC) to be configured;
    otherwise the flag is ignored and local auth remains available."""

    # Email / SMTP (for password reset)
    smtp_host: str | None = None
    """SMTP server hostname, e.g. ``smtp.gmail.com``."""
    smtp_port: int = 587
    """SMTP server port. Defaults to 587 (STARTTLS)."""
    smtp_user: str | None = None
    """SMTP authentication username."""
    smtp_password: str | None = None
    """SMTP authentication password."""
    email_from: str | None = None
    """Sender address used in outgoing emails, e.g. ``noreply@example.com``."""
    smtp_tls: bool = True
    """Whether to use STARTTLS when connecting to the SMTP server."""

    @property
    def password_reset_enabled(self) -> bool:
        """Return True when SMTP is fully configured and local auth is active.

        Returns:
            ``True`` if all required SMTP fields are set and local auth is
            enabled; ``False`` otherwise.
        """
        smtp_ready = bool(self.smtp_host and self.smtp_user and self.smtp_password and self.email_from)
        google_enabled = bool(self.google_client_id and self.google_client_secret)
        oidc_active = self.oidc_enabled and bool(self.oidc_configuration_url)
        any_external = google_enabled or oidc_active
        local_auth_on = not (self.local_auth_disabled and any_external)
        return smtp_ready and local_auth_on

    # Generic OIDC
    oidc_enabled: bool = False
    oidc_provider_name: str = "OpenID Connect"
    oidc_configuration_url: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    oidc_redirect_uri: str = "http://localhost:8000/api/v1/auth/oidc/callback"

    # Broker (general)
    broker_encryption_key: str | None = None
    """URL-safe base64 Fernet key used to encrypt stored OAuth tokens."""

    # Schwab OAuth
    schwab_oauth_mode: str = "paste"
    """OAuth completion mode: 'paste' (loopback copy/paste) or 'callback'."""
    schwab_redirect_uri: str = "https://127.0.0.1"
    """Absolute URL registered with Schwab for OAuth redirect and exchange."""

    @field_validator("schwab_oauth_mode")
    @classmethod
    def validate_schwab_oauth_mode(cls, value: str) -> str:
        normalized = value.strip().lower()
        allowed = {"paste", "callback"}
        if normalized not in allowed:
            raise ValueError(f"schwab_oauth_mode must be one of {allowed}, got {value!r}")
        return normalized

    # Optional external Schwab token service (per-account ``remote`` token source)
    schwab_token_service_app_id: str = "default"
    """App identifier sent to the token service in ``/v1/schwab/apps/{app_id}/...``."""
    schwab_token_service_timeout_seconds: float = 5.0
    """Timeout in seconds for every token-service request."""
    schwab_token_refresh_margin_seconds: int = 120
    """A cached token is renewed once fewer than this many seconds remain until ``expires_at``."""

    @field_validator("schwab_token_refresh_margin_seconds")
    @classmethod
    def validate_schwab_token_refresh_margin(cls, value: int) -> int:
        """Reject margins that reach the token service's guaranteed minimum lifetime."""
        if value < 0 or value >= SCHWAB_TOKEN_SERVICE_MIN_LIFETIME_SECONDS:
            raise ValueError(f"schwab_token_refresh_margin_seconds must be between 0 and {SCHWAB_TOKEN_SERVICE_MIN_LIFETIME_SECONDS - 1}, got {value}")
        return value

    # Market Data Hub
    market_data_hub_url: str | None = None
    """Base URL of the Market Data Hub, e.g. https://market-data-hub.example.com"""
    market_data_hub_provider: str | None = None
    """Optional provider override for the Market Data Hub (e.g. 'lseg'). When unset, the Hub's default provider is used."""

    # Object Storage
    storage_backend: str | None = None
    storage_bucket: str | None = None
    storage_proxy_url: str | None = None
    storage_public_url: str | None = None
    storage_access_key: str | None = None
    storage_secret_key: str | None = None
    storage_endpoint_url: str | None = None
    storage_presigned_get_ttl_seconds: int = 3600
    """Expiry for presigned GET URLs on trade images and check-in screenshots (seconds). Default: 1 hour."""
    storage_presigned_get_ttl_playbook_seconds: int = 14400
    """Expiry for presigned GET URLs on playbook attachments (seconds). Default: 4 hours."""

    @property
    def storage_presign_url(self) -> str | None:
        """Return the base URL used when generating presigned URLs.

        Preference order keeps backward compatibility:
        1) ``STORAGE_PROXY_URL`` (new)
        2) ``STORAGE_PUBLIC_URL`` (deprecated alias)
        3) ``STORAGE_ENDPOINT_URL``
        """
        return self.storage_proxy_url or self.storage_public_url or self.storage_endpoint_url

    # Cache
    redis_url: str | None = None

    # Fresh-Start Import
    fresh_start_timeout: int = 60
    """Wall-clock statement timeout (seconds) for the fresh-start DB transaction.

    Mapped to ``FRESH_START_TIMEOUT`` env var.  Defaults to 60 s.  Set to 0
    to disable the timeout (not recommended in production)."""

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(
        cls,
        value: Any,  # Any: pydantic-settings passes raw env values with unknown type
    ) -> Any:
        """Parse CORS origins from JSON arrays or comma-separated strings.

        Args:
            value: Raw CORS origins value from environment or defaults.

        Returns:
            A list of origin strings or the original value for Pydantic.
        """
        if isinstance(value, str):
            stripped_value = value.strip()
            if not stripped_value:
                return []
            if stripped_value.startswith("["):
                return stripped_value
            return [origin.strip() for origin in stripped_value.split(",") if origin.strip()]
        return value

    @field_validator("environment")
    @classmethod
    def validate_environment(cls, value: str) -> str:
        """Ensure environment is one of the accepted values.

        Args:
            value: Raw environment string from env var.

        Returns:
            Validated environment string.

        Raises:
            ValueError: If the value is not ``development`` or
                ``production``.
        """
        allowed = {"development", "production"}
        if value not in allowed:
            raise ValueError(f"environment must be one of {allowed}, got {value!r}")
        return value


def get_settings() -> Settings:
    """Construct and return the application Settings object.

    Returns:
        A fully-validated :class:`Settings` instance.
    """
    return Settings()  # type: ignore[call-arg]  # pydantic-settings populates fields from env vars


settings: Settings = get_settings()
