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

"""Pydantic DTOs for Account request and response shapes."""

import re
import uuid
from decimal import Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.constants import (
    ACCOUNT_NAME_MAX_LENGTH,
    ACCOUNT_NAME_MIN_LENGTH,
    ACCOUNT_NUMBER_MAX_LENGTH,
    GENERIC_ID_STRATEGY_KEY,
    SCHEDULED_SYNC_DEFAULT_LOOKBACK_DAYS,
    SCHEDULED_SYNC_DEFAULT_TIME,
    SCHEDULED_SYNC_DEFAULT_TIMEZONE,
    SCHEDULED_SYNC_DEFAULT_WEEKDAYS,
    SCHEDULED_SYNC_MAX_LOOKBACK_DAYS,
    SCHEDULED_SYNC_MIN_LOOKBACK_DAYS,
    SCHWAB_TOKEN_SERVICE_URL_KEY,
    SCHWAB_TOKEN_SOURCE_KEY,
    SCHWAB_TOKEN_SOURCE_PROPERTY_KEYS,
    SCHWAB_TOKEN_SOURCE_VALUES,
    SNAPTRADE_LINK_PROPERTY_KEYS,
)
from app.models.account import AccountType
from app.schemas.snaptrade import SnapTradeLinkInfo
from app.services.brokers.schwab.token_service import validate_token_service_url

# ── Import/sync settings per account ─────────────────────────────────────────

FlexFromDatePreset = Literal["7d", "30d", "90d", "180d", "360d", "mtd", "ytd", "custom"]

_TIME_HH_MM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class AccountSettings(BaseModel):
    """Per-account import and sync preferences.

    These settings are stored as a JSONB blob on the ``accounts`` row and
    are loaded alongside the account on every read.

    Attributes:
        sync_days: Number of past days to fetch when using the broker API
            sync endpoint.  Defaults to ``30``.
        flex_from_date_preset: Controls the Flex import date-range mode.
            Supports dynamic offsets ('7d', '30d', '90d', '180d', '360d'),
            'mtd' (month-to-date), 'ytd' (year-to-date), or 'custom' for
            an explicit ``flex_custom_from_date`` value.
        flex_custom_from_date: Explicit start date (``YYYYMMDD``) used when
            ``flex_from_date_preset`` is ``"custom"``.  ``None`` otherwise.
    """

    sync_days: int = Field(
        default=30,
        ge=1,
        le=365,
        description=("Number of past days to pull via broker API sync. Must be between 1–365."),
        examples=[7, 30, 90, 180, 365],
    )
    flex_from_date_preset: FlexFromDatePreset = Field(
        default="ytd",
        description=("Controls the Flex import date-range mode: 'ytd' = January 1st of the current year, 'custom' = the explicit flex_custom_from_date value."),
        examples=["ytd", "custom"],
    )
    flex_custom_from_date: str | None = Field(
        default=None,
        description=("Explicit Flex import start date in YYYYMMDD format. Only used when flex_from_date_preset is 'custom'."),
        examples=["20250101", None],
    )

    snaptrade_last_sync_at: AwareDatetime | None = Field(
        default=None,
        description="UTC timestamp of the last successful SnapTrade fetch. Maintained by the server.",
        examples=["2026-12-14T10:00:00Z", None],
    )
    scheduled_sync_enabled: bool = Field(
        default=False,
        description="Enable automatic scheduled broker sync for this account.",
    )
    scheduled_sync_time: str = Field(
        default=SCHEDULED_SYNC_DEFAULT_TIME,
        description="Local wall-clock time (24-hour HH:MM) when scheduled sync runs.",
        examples=["07:00"],
    )
    scheduled_sync_weekdays: list[int] = Field(
        default_factory=lambda: list(SCHEDULED_SYNC_DEFAULT_WEEKDAYS),
        description="Weekdays when scheduled sync runs (0=Monday .. 6=Sunday). Defaults to Monday–Friday.",
        examples=[[0, 1, 2, 3, 4]],
    )
    scheduled_sync_timezone: str = Field(
        default=SCHEDULED_SYNC_DEFAULT_TIMEZONE,
        description="IANA time zone name used to evaluate scheduled_sync_time and weekdays.",
        examples=["UTC", "Europe/Berlin", "America/New_York"],
    )
    scheduled_sync_lookback_days: int = Field(
        default=SCHEDULED_SYNC_DEFAULT_LOOKBACK_DAYS,
        ge=SCHEDULED_SYNC_MIN_LOOKBACK_DAYS,
        le=SCHEDULED_SYNC_MAX_LOOKBACK_DAYS,
        description="Number of past days fetched by scheduled sync (1–30).",
        examples=[2, 7, 14, 30],
    )

    @field_validator("flex_custom_from_date")
    @classmethod
    def validate_date_format(cls, v: str | None) -> str | None:
        """Validate that the date string matches YYYYMMDD format."""
        if v is None:
            return v
        if len(v) != 8 or not v.isdigit():
            raise ValueError("flex_custom_from_date must be in YYYYMMDD format.")
        return v

    @field_validator("scheduled_sync_time")
    @classmethod
    def validate_scheduled_sync_time(cls, v: str) -> str:
        """Validate that the scheduled time uses 24-hour HH:MM format."""
        if not _TIME_HH_MM_RE.match(v):
            raise ValueError("scheduled_sync_time must be in HH:MM 24-hour format.")
        return v

    @field_validator("scheduled_sync_weekdays", mode="before")
    @classmethod
    def validate_scheduled_sync_weekdays(cls, v: Any) -> list[int]:
        """Validate a non-empty, duplicate-free list of weekdays (0=Mon .. 6=Sun)."""
        if not isinstance(v, list) or not v:
            raise ValueError("scheduled_sync_weekdays must be a non-empty list of integers between 0 and 6.")
        seen: set[int] = set()
        for item in v:
            if isinstance(item, bool) or not isinstance(item, int) or item < 0 or item > 6:
                raise ValueError("scheduled_sync_weekdays entries must be integers between 0 and 6.")
            if item in seen:
                raise ValueError("scheduled_sync_weekdays must not contain duplicate weekdays.")
            seen.add(item)
        return sorted(seen)

    @field_validator("scheduled_sync_timezone")
    @classmethod
    def validate_scheduled_sync_timezone(cls, v: str) -> str:
        """Validate that the timezone string is a known IANA time zone name."""
        if not v or v != v.strip() or v.startswith("/") or ".." in v:
            raise ValueError("scheduled_sync_timezone must be a valid IANA time zone name.")
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, KeyError, ValueError):
            raise ValueError(f"Unknown IANA time zone: {v!r}.") from None
        return v


def validate_token_source_properties(properties: dict[str, str] | None, account_type: AccountType | None) -> None:
    """Validate the Schwab token-source properties of a create or update request.

    Checks the ``schwab_token_source`` value, the token-service URL, that the three
    keys are spelled exactly in lowercase, and that they are only used on Schwab
    accounts. ``account_type`` is ``None`` for an update that keeps the stored type;
    the service layer checks that case against the stored account.

    Args:
        properties: Property map of the request, or ``None``.
        account_type: Account type of the request, if it is known.

    Raises:
        ValueError: If a rule is violated.
    """
    if not properties:
        return
    token_keys = {key.lower() for key in SCHWAB_TOKEN_SOURCE_PROPERTY_KEYS}
    used = [key for key in properties if key.lower() in token_keys]
    if not used:
        return
    for key in used:
        if key not in SCHWAB_TOKEN_SOURCE_PROPERTY_KEYS:
            raise ValueError(f"Property key '{key}' must be spelled in lowercase")
    if account_type is not None and account_type != AccountType.SCHWAB:
        raise ValueError("Token-source properties are only allowed for schwab accounts")
    source = properties.get(SCHWAB_TOKEN_SOURCE_KEY)
    if source is not None and source not in SCHWAB_TOKEN_SOURCE_VALUES:
        raise ValueError(f"{SCHWAB_TOKEN_SOURCE_KEY} must be one of {sorted(SCHWAB_TOKEN_SOURCE_VALUES)}")
    url = properties.get(SCHWAB_TOKEN_SERVICE_URL_KEY)
    if url is not None and url.strip():
        validate_token_service_url(url)


class AccountCreate(BaseModel):
    """Request schema for creating a new trading account.

    Attributes:
        name: Human-readable account name (e.g. "Interactive Brokers Main").
        account_number: Optional broker account number (e.g. "U1234567").
        type: Account/broker type. Defaults to ``MANUAL``.
        properties: Optional mapping of broker credential keys to plaintext
            values.  The service layer encrypts each value before storage.
            Pass ``null`` or omit to create an account without credentials.
        settings: Optional per-account import/sync settings. Defaults apply
            when omitted.
    """

    name: str = Field(
        ...,
        min_length=ACCOUNT_NAME_MIN_LENGTH,
        max_length=ACCOUNT_NAME_MAX_LENGTH,
        description="Human-readable account label (e.g. 'Interactive Brokers Main').",
        examples=["Interactive Brokers Main", "Schwab Cash Account"],
    )
    account_number: str | None = Field(
        default=None,
        max_length=ACCOUNT_NUMBER_MAX_LENGTH,
        description="Optional broker account number (e.g. 'U1234567').",
        examples=["U1234567", None],
    )
    type: AccountType = Field(
        default=AccountType.MANUAL,
        description=(
            "Account/broker type. Use 'schwab' for Charles Schwab, 'ibkr' for Interactive Brokers, "
            "'snaptrade' for SnapTrade-connected brokerages, 'generic' for file-only imports, "
            "or 'manual' for a manual account."
        ),
        examples=["manual", "schwab", "ibkr", "snaptrade"],
    )
    properties: dict[str, str] | None = Field(
        default=None,
        description=(
            "Optional map of broker credential keys to plaintext values "
            "(e.g. {'SCHWAB_APP_KEY': '...', 'SCHWAB_APP_SECRET': '...'}).  "
            "Values are encrypted at rest. Pass null or omit to skip."
        ),
        examples=[
            {"SCHWAB_APP_KEY": "abc123", "SCHWAB_APP_SECRET": "xyz789"},
            None,
        ],
    )
    settings: AccountSettings | None = Field(
        default=None,
        description="Optional per-account import/sync settings.",
    )
    portfolio_id: uuid.UUID | None = Field(
        default=None,
        description="UUID of the portfolio this account belongs to.",
    )

    copy_credentials_from_account_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "SnapTrade only: copy the Client ID and Consumer Key from another owned SnapTrade account. "
            "Mutually exclusive with 'properties'. Link data is never copied."
        ),
    )

    @model_validator(mode="after")
    def _validate_properties(self) -> "AccountCreate":
        """Reject credentials for generic accounts and system-owned properties."""
        if self.properties and (self.type == AccountType.GENERIC or GENERIC_ID_STRATEGY_KEY in self.properties):
            raise ValueError("Credentials or system-owned properties are not allowed")
        if self.properties and SNAPTRADE_LINK_PROPERTY_KEYS & self.properties.keys():
            raise ValueError("SnapTrade link properties can only be set via the link endpoint")
        validate_token_source_properties(self.properties, self.type)
        if self.type == AccountType.SNAPTRADE and self.account_number is not None:
            raise ValueError("SnapTrade accounts take their account number from the linked sub-account")
        if self.copy_credentials_from_account_id is not None:
            if self.type != AccountType.SNAPTRADE:
                raise ValueError("copy_credentials_from_account_id is only allowed for snaptrade accounts")
            if self.properties:
                raise ValueError("copy_credentials_from_account_id and properties are mutually exclusive")
        return self


class AccountUpdate(BaseModel):
    """Request schema for partially updating a trading account.

    All fields are optional — only supplied fields are written.

    Attributes:
        name: Updated account name.
        account_number: Updated broker account number. Pass ``null`` to clear.
        type: Updated account/broker type.
        is_active: Updated active flag.
        properties: Optional map of broker credential keys to updated
            plaintext values.  Existing properties not included here are
            left unchanged (merge semantics).
        settings: Optional updated import/sync settings. Merges with existing
            settings (partial update semantics).
    """

    name: str | None = Field(
        default=None,
        min_length=ACCOUNT_NAME_MIN_LENGTH,
        max_length=ACCOUNT_NAME_MAX_LENGTH,
        description="Updated account label. Omit to leave unchanged.",
        examples=["IBKR Futures Account", None],
    )
    account_number: str | None = Field(
        default=None,
        max_length=ACCOUNT_NUMBER_MAX_LENGTH,
        description="Updated broker account number. Pass null to clear.",
        examples=["U7654321", None],
    )
    type: AccountType | None = Field(
        default=None,
        description="Updated account/broker type. Omit to leave unchanged.",
        examples=["schwab", None],
    )
    is_active: bool | None = Field(
        default=None,
        description="Updated active flag. Omit to leave unchanged.",
        examples=[False, None],
    )
    properties: dict[str, str] | None = Field(
        default=None,
        description=(
            "Optional map of broker credential keys to updated plaintext values. Upserts each supplied key-value pair; keys not listed here are unchanged."
        ),
        examples=[
            {"SCHWAB_APP_KEY": "new-key-value"},
            None,
        ],
    )
    settings: AccountSettings | None = Field(
        default=None,
        description="Optional updated import/sync settings. Omit to leave unchanged.",
    )

    @model_validator(mode="after")
    def _validate_properties(self) -> "AccountUpdate":
        """Reject system property injection and explicit generic credentials."""
        if self.properties and (self.type == AccountType.GENERIC or GENERIC_ID_STRATEGY_KEY in self.properties):
            raise ValueError("Credentials or system-owned properties are not allowed")
        if self.properties and SNAPTRADE_LINK_PROPERTY_KEYS & self.properties.keys():
            raise ValueError("SnapTrade link properties can only be set via the link endpoint")
        validate_token_source_properties(self.properties, self.type)
        return self


class AccountRead(BaseModel):
    """Response schema for a single trading account.

    Attributes:
        id: UUID primary key.
        user_id: UUID of the owning user.
        name: Account label.
        account_number: Optional broker account number.
        type: Account/broker type.
        currency: ISO-4217 currency code.
        is_active: Whether the account is active.
        settings: Per-account import/sync preferences. Returns defaults if
            no settings have been saved yet.
        created_at: UTC timestamp of account creation.
        has_api_keys: ``True`` if the account has any stored broker
            credentials (computed by the service layer, never read directly
            from the ORM).
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(
        ...,
        description="Unique account identifier (UUID v4).",
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6"],
    )
    user_id: uuid.UUID = Field(
        ...,
        description="UUID of the user who owns this account.",
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6"],
    )
    portfolio_id: uuid.UUID = Field(
        ...,
        description="UUID of the portfolio this account belongs to.",
    )
    portfolio_name: str | None = Field(
        default=None,
        description="Name of the portfolio this account belongs to.",
        examples=["Default Portfolio", None],
    )
    name: str = Field(
        ...,
        description="Human-readable account label.",
        examples=["Interactive Brokers Main"],
    )
    account_number: str | None = Field(
        default=None,
        description="Optional broker account number (e.g. 'U1234567').",
        examples=["U1234567", None],
    )
    type: AccountType = Field(
        ...,
        description="Account/broker type (manual, schwab, ibkr, generic, snaptrade).",
        examples=["manual", "schwab", "ibkr", "snaptrade"],
    )
    currency: str = Field(
        ...,
        description="ISO-4217 currency code for the account.",
        examples=["USD"],
    )
    is_active: bool = Field(
        ...,
        description="Whether this account is currently active.",
        examples=[True],
    )
    settings: AccountSettings = Field(
        default_factory=AccountSettings,
        description=("Per-account import/sync settings. Returns defaults if not yet configured."),
        validate_default=True,
    )

    @field_validator("settings", mode="before")
    @classmethod
    def validate_settings(cls, v: Any) -> Any:
        """Ensure settings is never None; return default AccountSettings instead."""
        if v is None:
            return {}
        return v

    created_at: AwareDatetime = Field(
        ...,
        description="UTC timestamp of account creation.",
        examples=["2024-03-15T09:30:00Z"],
    )
    has_api_keys: bool = Field(
        default=False,
        description=(
            "True if the account has stored broker credentials (for snaptrade: both credentials plus a linked sub-account). Computed by the service layer."
        ),
        examples=[True, False],
    )
    snaptrade_link: SnapTradeLinkInfo | None = Field(
        default=None,
        description="Non-secret SnapTrade link metadata; null for other account types or when unlinked.",
    )
    last_sync_success: "AccountSyncSuccessSummary | None" = Field(
        default=None,
        description="Newest successful manual or scheduled broker sync, or null if none.",
    )
    last_sync_error: "AccountSyncErrorSummary | None" = Field(
        default=None,
        description="Newest failed or interrupted (>30 min running) broker sync, or null if none.",
    )


class AccountSyncSuccessSummary(BaseModel):
    """Summary of the latest successful broker sync for an account."""

    trigger: Literal["scheduled", "manual"] = Field(..., description="Whether the run was scheduled or manual.")
    started_at: AwareDatetime = Field(..., description="UTC timestamp when the sync started.")
    finished_at: AwareDatetime = Field(..., description="UTC timestamp when the sync finished.")
    trades_created: int = Field(..., ge=0, description="Number of new trades created by this sync.")
    executions_created: int = Field(..., ge=0, description="Number of new executions inserted by this sync.")


class AccountSyncErrorSummary(BaseModel):
    """Summary of the latest failed or interrupted broker sync for an account."""

    trigger: Literal["scheduled", "manual"] = Field(..., description="Whether the run was scheduled or manual.")
    started_at: AwareDatetime = Field(..., description="UTC timestamp when the sync started.")
    finished_at: AwareDatetime | None = Field(default=None, description="UTC timestamp when the sync failed, or null if interrupted.")
    error_message: str = Field(..., description="Credential-free error summary.")


class AccountCredentialsRead(BaseModel):
    """Response schema for plaintext account credentials.

    Attributes:
        properties: Map of credential keys to plaintext values.
    """

    properties: dict[str, str] = Field(
        default_factory=dict,
        description=("Plaintext account credential values keyed by property name. Returned only to the owning authenticated user."),
        examples=[
            {"ibkr_flex_token": "abc123", "ibkr_flex_query_id": "98765"},
            {"schwab_app_key": "key-123", "schwab_app_secret": "secret-456"},
        ],
    )
    stored_write_only_keys: list[str] = Field(
        default_factory=list,
        description="Write-only property keys that are stored but never returned (e.g. snaptrade_consumer_key).",
        examples=[["snaptrade_consumer_key"], []],
    )


class AccountMetrics(BaseModel):
    """Aggregate metrics for a single trading account.

    Attributes:
        total_dividends: Total dividends received in this account (in EUR).
        total_withholding_tax: Total withholding tax paid in this account (in EUR).
    """

    total_dividends: Decimal = Field(
        default=Decimal("0.0"),
        description="Total dividends received across this account.",
        examples=["150.50"],
    )
    total_withholding_tax: Decimal = Field(
        default=Decimal("0.0"),
        description="Total withholding tax paid across this account.",
        examples=["-22.50"],
    )
