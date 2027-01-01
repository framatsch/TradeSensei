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

"""Pydantic DTOs for Trade request and response shapes."""

import contextlib
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_serializer, field_validator, model_validator

from app.core.config import settings
from app.core.constants import JOURNAL_MAX_LENGTH, SYMBOL_MAX_LENGTH, SYMBOL_MIN_LENGTH
from app.models.trade import AssetClass, Direction
from app.schemas.annotation_definition import TradeAnnotationResponse
from app.schemas.annotation_filter import AnnotationFilterItem
from app.schemas.execution import LogicalExecutionCreate, LogicalExecutionRead
from app.schemas.note import TradeNoteRead
from app.schemas.taxonomy import TaxonomyResponse

# Sentinel singleton used to distinguish "field not provided" from "field set to None"
_UNSET: object = object()


class TradeImageUploadUrlRequest(BaseModel):
    """Request schema to obtain a trade image upload URL."""

    filename: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Original file name.",
    )
    content_type: str = Field(
        ...,
        description="MIME type of the file to upload.",
    )


class TradeImageUploadUrlResponse(BaseModel):
    """Response schema containing presigned and public URLs."""

    presigned_url: str = Field(..., description="Short-lived presigned PUT URL.")
    key: str = Field(..., description="Storage reference in {bucket}/{key} format to store in image_urls.")


class TradePartialCloseRequest(BaseModel):
    """Payload for splitting an open trade by closing a portion of it.

    This request is used to 'trim' a position (e.g., selling 5 out of 20 shares).
    The original trade's quantity is reduced, and a new closed trade is
    created with the specified exit details and a deep copy of all metadata.

    Attributes:
        quantity: Amount to close (must be > 0 and <= original trade quantity).
        exit_price: Execution price for this partial close.
        closed_at: Timezone-aware UTC timestamp of the close.
        exit_commission: Additional commission paid for this exit.
    """

    quantity: Decimal = Field(..., gt=Decimal("0"))
    exit_price: Decimal = Field(..., ge=Decimal("0"))
    closed_at: datetime = Field(...)
    exit_commission: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))

    @field_validator("closed_at")
    @classmethod
    def check_utc(cls, v: datetime) -> datetime:
        """Ensure the timestamp is timezone-aware and set to UTC."""
        if v.tzinfo is None:
            raise ValueError("closed_at must be timezone-aware (UTC).")
        return v.astimezone(UTC) if v.tzinfo != UTC else v


class TradeCreate(BaseModel):
    """Internal schema for creating a new trade, including the resolved user_id.

    This schema is used by the service and repository layers only.
    The ``user_id`` field is injected by the route handler from the
    authenticated user — it is never supplied by an API client.

    See :class:`TradeCreateRequest` for the public-facing API request body.

    Attributes:
        user_id: UUID of the owning user — injected by the route handler.
        symbol: Ticker symbol (e.g. ``"AAPL"``).
        direction: Long or short.
        asset_class: Asset class of the instrument.
        quantity: Number of units / contracts traded.
        entry_price: Execution price at open.
        exit_price: Execution price at close (omit for open trades).
        stop_loss: Optional stop-loss price.
        take_profit: Optional take-profit price.
        opened_at: Timezone-aware UTC timestamp of position open.
        closed_at: Timezone-aware UTC timestamp of position close.
        pnl: Realised PnL (may be supplied manually; computed in later
            iterations).
        commission: Total commission paid; defaults to zero.
        journal: Free-text journal.
    """

    user_id: uuid.UUID | None = None
    position_id: uuid.UUID | None = Field(
        default=None,
        description=("Stable business-position identifier shared across split-derived trades. When omitted, a new position is created."),
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6", None],
    )
    broker_conid: str | None = Field(default=None, description="Broker contract identifier.")
    multiplier: int = Field(default=1, description="Contract multiplier.")
    symbol: str = Field(
        ...,
        min_length=SYMBOL_MIN_LENGTH,
        max_length=SYMBOL_MAX_LENGTH,
        description=("Ticker symbol of the traded instrument. Maximum 30 characters (e.g. 'AAPL', 'EURUSD', 'CHTR  251003P00240000')."),
        examples=["AAPL", "EURUSD", "BTCUSDT", "ES"],
    )
    direction: Direction = Field(
        ...,
        description=("Trade direction — 'LONG' for a buy position, 'SHORT' for a sell position."),
        examples=["LONG", "SHORT"],
    )
    asset_class: AssetClass | None = Field(
        default=None,
        description=("Asset class of the traded instrument. One of: EQUITY, OPTION, FUTURE, FOREX, CRYPTO. Null for COMBO trades."),
        examples=["EQUITY", "FOREX", "CRYPTO", None],
    )
    is_combo: bool = Field(
        default=False,
        description="True when this trade is a multi-instrument COMBO position.",
        examples=[False, True],
    )
    quantity: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description=("Number of units, shares, or contracts traded. Must be greater than zero."),
        examples=["100", "1.5", "0.01", None],
    )
    entry_price: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=("Execution price at which the position was opened. Must be greater than zero."),
        examples=["150.25", "1.0823", "42350.00", None],
    )
    exit_price: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=("Execution price at which the position was closed. Omit or set to null for trades that are still open."),
        examples=["155.00", "1.0901", None],
    )
    stop_loss: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=("Stop-loss price level for the trade. Omit or set to null if no stop-loss was set."),
        examples=["148.00", "1.0780", None],
    )
    take_profit: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=("Take-profit price level for the trade. Omit or set to null if no take-profit was set."),
        examples=["158.00", "1.0950", None],
    )
    opened_at: datetime = Field(
        ...,
        description=("Timezone-aware UTC timestamp of when the position was opened. Naive datetimes (without timezone info) are rejected."),
        examples=["2024-03-15T09:30:00Z", "2024-03-15T09:30:00+00:00"],
    )
    closed_at: datetime | None = Field(
        default=None,
        description=(
            "Timezone-aware UTC timestamp of when the position was closed. Omit or set to null for trades that are still open. Naive datetimes are rejected."
        ),
        examples=["2024-03-15T15:45:00Z", None],
    )
    pnl: Decimal | None = Field(
        default=None,
        description=(
            "Realised profit or loss for this trade in account currency. "
            "Can be supplied manually; automated computation is planned "
            "for a later iteration. Null for open trades."
        ),
        examples=["475.00", "-120.50", None],
    )
    net_pnl: Decimal | None = Field(
        default=None,
        description=("Realised net profit or loss for this trade in account currency. Null for open trades."),
        examples=["473.50", "-123.70", None],
    )
    commission: Decimal = Field(
        default=Decimal("0"),
        description="Total commission paid for this trade. Negative when the broker credits more than it charges. Defaults to zero.",
        examples=["1.50", "3.20", "0"],
    )
    journal: str | None = Field(
        default=None,
        max_length=JOURNAL_MAX_LENGTH,
        description=("Free-text journal attached to this trade, e.g. trade rationale, emotional state, or post-trade review."),
        examples=["Breakout above 50-day MA. Tight stop below consolidation.", None],
    )
    user_rating: int | None = Field(
        default=None,
        ge=1,
        le=5,
        description=("Optional user rating for this trade on a 1-5 scale. Null if no rating was set."),
        examples=[1, 3, 5, None],
    )
    tradingview_link: str | None = Field(
        default=None,
        description="Optional link to a TradingView chart for this trade.",
        examples=["https://www.tradingview.com/chart/...", None],
    )
    image_urls: list[str] = Field(
        default_factory=list,
        description="List of image storage references in '{bucket}/{key}' format for this trade.",
        examples=[["tradesensei/trades/user-1/image1.png"], []],
    )
    currency: str | None = Field(
        default=None,
        min_length=3,
        max_length=3,
        description=("ISO-4217 currency code of the trade (e.g. 'USD'). Set automatically by broker importers."),
        examples=["USD", None],
    )
    pnl_eur: Decimal | None = Field(
        default=None,
        description=(
            "Realised P&L converted to EUR at the official Bundesbank daily rate on the trade date. Null for open trades or when the rate is unavailable."
        ),
        examples=["432.50", "-98.20", None],
    )
    net_pnl_eur: Decimal | None = Field(
        default=None,
        description=(
            "Realised net P&L converted to EUR at the official Bundesbank daily rate on the trade date. Null for open trades or when the rate is unavailable."
        ),
        examples=["430.50", "-100.20", None],
    )
    account_id: uuid.UUID | None = Field(
        default=None,
        description=("UUID of the broker account this trade belongs to. Omit to create an unassigned trade."),
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6", None],
    )
    playbook_id: uuid.UUID | None = Field(
        default=None,
        description=("UUID of the playbook (strategy) to associate with this trade. Omit or set to null for no playbook."),
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6", None],
    )
    taxonomy_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description=("List of taxonomy UUIDs to attach to this trade. All UUIDs must belong to the authenticated user."),
        examples=[["3fa85f64-5717-4562-b3fc-2c963f66afa6"], []],
    )
    executions: list[LogicalExecutionCreate] | None = Field(
        default=None,
        description="Optional list of manual execution legs to create with the trade.",
    )
    broker_order_id: str | None = Field(
        default=None,
        max_length=100,
        description=("External broker order identifier used for deduplication during live broker syncs. Set automatically by broker importers."),
        examples=["1234567890", None],
    )
    is_manually_edited: bool = Field(
        default=False,
        description=("When True, this trade was manually corrected and will be skipped on subsequent broker re-imports."),
        examples=[False, True],
    )
    db_trade_id: uuid.UUID | None = Field(
        default=None,
        exclude=True,
        description=(
            "Internal field — set by the import service when this TradeCreate "
            "originated from an existing open DB row that should be *updated* "
            "rather than inserted.  Never persisted to the database."
        ),
    )
    is_mixed_execution: bool = Field(
        default=False,
        exclude=True,
        description=("Internal flag — set when IBKR openCloseIndicator='C;O'. Tells the aggregator this execution flips the position."),
    )
    open_close: str | None = Field(
        default=None,
        exclude=True,
        description=("Internal field — per-leg open/close marker ('O'/'C'/None) derived by broker parsers."),
    )
    net_cash: Decimal | None = Field(
        default=None,
        exclude=True,
        description=("Internal field — raw-leg net cash value used for combo direction derivation."),
    )
    source_execution_id: uuid.UUID | str | None = Field(
        default=None,
        exclude=True,
        description=(
            "Internal field — set during aggregation to track which "
            "LogicalExecution this TradeCreate originated from. "
            "Used for split-aware execution linking. "
            "Accepts UUID for database-backed executions or string for "
            "raw/transient executions (e.g. during Ground Truth aggregation)."
        ),
    )
    closing_execution_id: uuid.UUID | str | None = Field(
        default=None,
        exclude=True,
        description=(
            "Internal field — set during FIFO aggregation to track which "
            "LogicalExecution closed this round-trip trade. "
            "Used for split-aware execution linking of exit legs. "
            "Accepts UUID for database-backed executions or string for "
            "raw/transient executions."
        ),
    )
    source_qty_factor: Decimal = Field(
        default=Decimal("1"),
        exclude=True,
        description=("Internal multiplier for quantity matching. Accounts for stock splits during FIFO aggregation."),
    )
    commission_used_open: Decimal | None = Field(
        default=None,
        exclude=True,
        description="Internal field — portion of opening commission for this match.",
    )
    commission_used_close: Decimal | None = Field(
        default=None,
        exclude=True,
        description="Internal field — portion of closing commission for this match.",
    )
    source_commission: Decimal | None = Field(
        default=None,
        exclude=True,
        description=("Internal field — original execution commission before aggregation. Used to proportionally allocate commission during split-linking."),
    )

    @field_validator("opened_at", "closed_at", mode="after")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        """Reject naive datetimes — all timestamps must carry timezone info.

        Args:
            value: Parsed datetime value (already coerced from string by Pydantic).

        Returns:
            The original value unchanged if it is timezone-aware or None.

        Raises:
            ValueError: If the supplied ``datetime`` has no ``tzinfo``.
        """
        if value is not None and value.tzinfo is None:
            raise ValueError("Datetime must be timezone-aware (include UTC offset).")
        return value

    @model_validator(mode="after")
    def validate_dates(self) -> "TradeCreate":
        """Ensure closed_at is strictly after opened_at when both are provided.

        Returns:
            The validated model instance.

        Raises:
            ValueError: If ``closed_at`` is before ``opened_at``.
        """
        if self.closed_at is not None and self.closed_at < self.opened_at:
            raise ValueError("closed_at must be after opened_at")
        if not self.is_combo:
            if self.asset_class is None:
                raise ValueError("asset_class is required when is_combo is false")
            if self.quantity is None:
                raise ValueError("quantity is required when is_combo is false")
            if self.entry_price is None:
                raise ValueError("entry_price is required when is_combo is false")
        return self


class TradeCreateRequest(BaseModel):
    """Public API request body for creating a new trade.

    This is the schema exposed in the OpenAPI documentation and used as the
    FastAPI request body type in route handlers.  It does **not** contain
    ``user_id`` — that field is injected by the handler from the authenticated
    user and merged into :class:`TradeCreate` before service calls.

    Attributes:
        symbol: Ticker symbol (e.g. ``"AAPL"``).
        direction: Long or short.
        asset_class: Asset class of the instrument.
        quantity: Number of units / contracts traded.
        entry_price: Execution price at open.
        exit_price: Execution price at close (omit for open trades).
        stop_loss: Optional stop-loss price.
        take_profit: Optional take-profit price.
        opened_at: Timezone-aware UTC timestamp of position open.
        closed_at: Timezone-aware UTC timestamp of position close.
        pnl: Realised PnL.
        commission: Total commission paid; defaults to zero.
        journal: Free-text journal.
        currency: ISO-4217 currency code (e.g. ``"USD"``).
        pnl_eur: Realised P&L in EUR (optional, set by broker importers or manually).
        account_id: Optional broker account UUID.
        playbook_id: Optional playbook UUID.
        taxonomy_ids: List of taxonomy UUIDs to attach.
        commission: Total commission paid; defaults to zero.
        journal: Free-text journal.
        account_id: Optional broker account UUID.
        playbook_id: Optional playbook UUID.
        taxonomy_ids: List of taxonomy UUIDs to attach.
    """

    symbol: str = Field(
        ...,
        min_length=SYMBOL_MIN_LENGTH,
        max_length=SYMBOL_MAX_LENGTH,
        description=("Ticker symbol of the traded instrument. Maximum 30 characters (e.g. 'AAPL', 'EURUSD', 'CHTR  251003P00240000')."),
        examples=["AAPL", "EURUSD", "BTCUSDT", "ES"],
    )
    direction: Direction = Field(
        ...,
        description=("Trade direction — 'LONG' for a buy position, 'SHORT' for a sell position."),
        examples=["LONG", "SHORT"],
    )
    asset_class: AssetClass | None = Field(
        default=None,
        description=("Asset class of the traded instrument. One of: EQUITY, OPTION, FUTURE, FOREX, CRYPTO. Null for COMBO trades."),
        examples=["EQUITY", "FOREX", "CRYPTO", None],
    )
    is_combo: bool = Field(
        default=False,
        description="True when this trade is a multi-instrument COMBO position.",
        examples=[False, True],
    )
    quantity: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description=("Number of units, shares, or contracts traded. Must be greater than zero."),
        examples=["100", "1.5", "0.01", None],
    )
    entry_price: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=("Execution price at which the position was opened. Must be greater than zero."),
        examples=["150.25", "1.0823", "42350.00", None],
    )
    exit_price: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=("Execution price at which the position was closed. Omit or set to null for trades that are still open."),
        examples=["155.00", "1.0901", None],
    )
    stop_loss: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=("Stop-loss price level for the trade. Omit or set to null if no stop-loss was set."),
        examples=["148.00", "1.0780", None],
    )
    take_profit: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=("Take-profit price level for the trade. Omit or set to null if no take-profit was set."),
        examples=["158.00", "1.0950", None],
    )
    opened_at: datetime = Field(
        ...,
        description=("Timezone-aware UTC timestamp of when the position was opened. Naive datetimes (without timezone info) are rejected."),
        examples=["2024-03-15T09:30:00Z", "2024-03-15T09:30:00+00:00"],
    )
    closed_at: datetime | None = Field(
        default=None,
        description=(
            "Timezone-aware UTC timestamp of when the position was closed. Omit or set to null for trades that are still open. Naive datetimes are rejected."
        ),
        examples=["2024-03-15T15:45:00Z", None],
    )
    pnl: Decimal | None = Field(
        default=None,
        description=(
            "Realised profit or loss for this trade in account currency. "
            "Can be supplied manually; automated computation is planned "
            "for a later iteration. Null for open trades."
        ),
        examples=["475.00", "-120.50", None],
    )
    net_pnl: Decimal | None = Field(
        default=None,
        description=("Realised net profit or loss for this trade in account currency. Null for open trades."),
        examples=["473.50", "-123.70", None],
    )
    commission: Decimal = Field(
        default=Decimal("0"),
        ge=Decimal("0"),
        description="Total commission paid for this trade. Defaults to zero.",
        examples=["1.50", "3.20", "0"],
    )
    journal: str | None = Field(
        default=None,
        max_length=JOURNAL_MAX_LENGTH,
        description=("Free-text journal attached to this trade, e.g. trade rationale, emotional state, or post-trade review."),
        examples=["Breakout above 50-day MA. Tight stop below consolidation.", None],
    )
    user_rating: int | None = Field(
        default=None,
        ge=1,
        le=5,
        description="Optional user rating for this trade on a 1-5 scale.",
        examples=[1, 3, 5, None],
    )
    tradingview_link: str | None = Field(
        default=None,
        description="Optional link to a TradingView chart for this trade.",
        examples=["https://www.tradingview.com/chart/...", None],
    )
    image_urls: list[str] = Field(
        default_factory=list,
        description="List of image URLs for this trade.",
        examples=[["https://example.com/image1.png"], []],
    )
    currency: str | None = Field(
        default=None,
        min_length=3,
        max_length=3,
        description=("ISO-4217 currency code of the trade (e.g. 'USD'). Set automatically by broker importers; can also be set manually."),
        examples=["USD", None],
    )
    pnl_eur: Decimal | None = Field(
        default=None,
        description=("Realised P&L converted to EUR. Set automatically by broker importers at the official Bundesbank daily rate; can also be set manually."),
        examples=["432.50", "-98.20", None],
    )
    net_pnl_eur: Decimal | None = Field(
        default=None,
        description=(
            "Realised net P&L converted to EUR. Set automatically by broker importers at the official Bundesbank daily rate; can also be set manually."
        ),
        examples=["430.50", "-100.20", None],
    )
    account_id: uuid.UUID | None = Field(
        default=None,
        description=("UUID of the broker account this trade belongs to. Omit to create an unassigned trade."),
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6", None],
    )
    playbook_id: uuid.UUID | None = Field(
        default=None,
        description=("UUID of the playbook (strategy) to associate with this trade. Omit or set to null for no playbook."),
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6", None],
    )
    taxonomy_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description=("List of taxonomy UUIDs to attach to this trade. All UUIDs must belong to the authenticated user."),
        examples=[["3fa85f64-5717-4562-b3fc-2c963f66afa6"], []],
    )
    executions: list[LogicalExecutionCreate] | None = Field(
        default=None,
        description="Optional list of manual execution legs to create with the trade.",
    )

    @field_validator("opened_at", "closed_at", mode="after")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        """Reject naive datetimes — all timestamps must carry timezone info.

        Args:
            value: Parsed datetime value (already coerced from string by Pydantic).

        Returns:
            The original value unchanged if it is timezone-aware or None.

        Raises:
            ValueError: If the supplied ``datetime`` has no ``tzinfo``.
        """
        if value is not None and value.tzinfo is None:
            raise ValueError("Datetime must be timezone-aware (include UTC offset).")
        return value

    @model_validator(mode="after")
    def validate_dates(self) -> "TradeCreateRequest":
        """Ensure closed_at is strictly after opened_at when both are provided.

        Returns:
            The validated model instance.

        Raises:
            ValueError: If ``closed_at`` is before ``opened_at``.
        """
        if self.closed_at is not None and self.closed_at < self.opened_at:
            raise ValueError("closed_at must be after opened_at")
        if not self.is_combo:
            if self.asset_class is None:
                raise ValueError("asset_class is required when is_combo is false")
            if self.quantity is None:
                raise ValueError("quantity is required when is_combo is false")
            if self.entry_price is None:
                raise ValueError("entry_price is required when is_combo is false")
        return self

    @field_validator("image_urls")
    @classmethod
    def validate_image_urls(cls, v: list[str] | None) -> list[str] | None:
        if v:
            allowed_bucket = settings.storage_bucket
            for storage_ref in v:
                if "://" in storage_ref or "/" not in storage_ref:
                    raise ValueError("image_urls entries must use '{bucket}/{key}' format")
                if allowed_bucket:
                    bucket = storage_ref.split("/", 1)[0]
                    if bucket != allowed_bucket:
                        raise ValueError(f"image_urls entries must reference the configured storage bucket '{allowed_bucket}'")
        return v

    def to_trade_create(self, user_id: uuid.UUID) -> "TradeCreate":
        """Convert this request to an internal :class:`TradeCreate` with user_id set.

        Args:
            user_id: UUID of the authenticated user, injected by the route handler.

        Returns:
            A :class:`TradeCreate` ready for use by the service layer.
        """
        return TradeCreate(
            user_id=user_id,
            **self.model_dump(),
        )


class TradeUpdate(BaseModel):
    """Request schema for partially updating an existing trade.

    All fields are optional.  Pydantic v2 distinguishes between a field
    that was **omitted** (not in ``model_fields_set``) and one that was
    **explicitly set to** ``null`` (present in ``model_fields_set`` with
    value ``None``).  The repository layer uses
    ``model_dump(exclude_unset=True)`` so that:

    - Omitting a field → the DB column is left unchanged.
    - Sending ``"field": null`` → the DB column is set to ``NULL``.

    This is particularly important for nullable optional fields such as
    ``stop_loss`` and ``take_profit``.

    Attributes:
        symbol: Updated ticker symbol.
        direction: Updated direction.
        asset_class: Updated asset class.
        stop_loss: Updated stop-loss level; ``null`` clears it.
        take_profit: Updated take-profit level; ``null`` clears it.
        journal: Updated journal text.
    """

    symbol: str | None = Field(
        default=None,
        min_length=SYMBOL_MIN_LENGTH,
        max_length=SYMBOL_MAX_LENGTH,
        description=("Updated ticker symbol. Maximum 30 characters. Omit to leave unchanged."),
        examples=["AAPL", "EURUSD", None],
    )
    direction: Direction | None = Field(
        default=None,
        description=("Updated trade direction — 'LONG' or 'SHORT'. Omit to leave unchanged."),
        examples=["LONG", "SHORT", None],
    )
    asset_class: AssetClass | None = Field(
        default=None,
        description=("Updated asset class of the instrument. Omit to leave unchanged."),
        examples=["EQUITY", "CRYPTO", None],
    )
    stop_loss: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=(
            "Updated stop-loss price level. Set to null to remove the stop-loss. "
            "Omit to leave unchanged. "
            "Pydantic v2 tracks whether this field was explicitly set via "
            "``model_fields_set``; the repository uses "
            "``model_dump(exclude_unset=True)`` "
            "so that an explicit ``null`` clears the field while omitting it "
            "leaves it unchanged."
        ),
        examples=["149.00", None],
    )
    take_profit: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        description=(
            "Updated take-profit price level. Set to null to remove the take-profit. "
            "Omit to leave unchanged. "
            "Pydantic v2 tracks whether this field was explicitly set via "
            "``model_fields_set``; the repository uses "
            "``model_dump(exclude_unset=True)`` "
            "so that an explicit ``null`` clears the field while omitting it "
            "leaves it unchanged."
        ),
        examples=["160.00", None],
    )
    journal: str | None = Field(
        default=None,
        max_length=JOURNAL_MAX_LENGTH,
        description=("Updated free-text journal. Set to null to clear existing journal. Omit to leave unchanged."),
        examples=["Revised entry — slippage on open.", None],
    )
    user_rating: int | None = Field(
        default=None,
        ge=1,
        le=5,
        description=("Updated user rating on a 1-5 scale. Set to null to clear existing rating. Omit to leave unchanged."),
        examples=[1, 3, 5, None],
    )
    tradingview_link: str | None = Field(
        default=None,
        description=("Updated TradingView link. Set to null to clear. Omit to leave unchanged."),
        examples=["https://www.tradingview.com/chart/...", None],
    )
    image_urls: list[str] | None = Field(
        default=None,
        description=(
            "Replacement list of image URLs. "
            "When supplied, existing image URLs are replaced with this set. "
            "Omit to leave image URLs unchanged. "
            "Pass an empty list ``[]`` to remove all images."
        ),
        examples=[["https://example.com/image.png"], [], None],
    )
    playbook_id: uuid.UUID | None = Field(
        default=None,
        description=("Updated playbook UUID. Set to null to clear. Omit to leave unchanged."),
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6", None],
    )
    taxonomy_ids: list[uuid.UUID] | None = Field(
        default=None,
        description=(
            "Replacement list of taxonomy UUIDs. When supplied, existing taxonomies "
            "are replaced with this set. Omit to leave taxonomies unchanged. "
            "Pass an empty list ``[]`` to remove all taxonomies."
        ),
        examples=[["3fa85f64-5717-4562-b3fc-2c963f66afa6"], [], None],
    )

    @field_validator("image_urls")
    @classmethod
    def validate_image_urls(cls, v: list[str] | None) -> list[str] | None:
        if v:
            allowed_bucket = settings.storage_bucket
            for storage_ref in v:
                if "://" in storage_ref or "/" not in storage_ref:
                    raise ValueError("image_urls entries must use '{bucket}/{key}' format")
                if allowed_bucket:
                    bucket = storage_ref.split("/", 1)[0]
                    if bucket != allowed_bucket:
                        raise ValueError(f"image_urls entries must reference the configured storage bucket '{allowed_bucket}'")
        return v


class TradeRead(BaseModel):
    """Response schema returned for a single trade.

    Attributes:
        id: UUID primary key.
        symbol: Ticker symbol.
        direction: Long or short.
        asset_class: Asset class.
        quantity: Position size.
        entry_price: Open execution price.
        exit_price: Close execution price (``None`` if still open).
        stop_loss: Stop-loss price (``None`` if not set).
        take_profit: Take-profit price (``None`` if not set).
        opened_at: Timestamp of position open.
        closed_at: Timestamp of position close (``None`` if still open).
        pnl: Realised PnL (``None`` if not yet closed / calculated).
        commission: Commission paid.
        journal: Free-text journal.
        playbook_id: Optional UUID of the associated playbook.
        trade_notes: List of psychological / review notes on this trade.
        created_at: Row-creation timestamp.
        updated_at: Row-last-updated timestamp.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID = Field(
        ...,
        description=("Unique identifier (UUID v4) assigned to this trade by the database."),
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6"],
    )
    position_id: uuid.UUID | None = Field(
        default=None,
        description="Stable business-position identifier shared by related trades.",
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6"],
    )
    symbol: str = Field(
        ...,
        description="Ticker symbol of the traded instrument.",
        examples=["AAPL", "EURUSD", "BTCUSDT"],
    )
    direction: Direction = Field(
        ...,
        description=("Trade direction: 'LONG' for a buy position, 'SHORT' for a sell position."),
        examples=["LONG", "SHORT"],
    )
    asset_class: AssetClass | None = Field(
        ...,
        description="Asset class of the traded instrument.",
        examples=["EQUITY", "FOREX", "CRYPTO", None],
    )
    is_combo: bool = Field(
        default=False,
        description="True when this trade is a multi-instrument COMBO position.",
        examples=[False, True],
    )
    quantity: Decimal | None = Field(
        ...,
        description="Number of units, shares, or contracts traded.",
        examples=["100", "1.5", "0.01", None],
    )
    entry_price: Decimal | None = Field(
        ...,
        description="Execution price at which the position was opened.",
        examples=["150.25", "1.0823", "42350.00", None],
    )
    exit_price: Decimal | None = Field(
        ...,
        description=("Execution price at which the position was closed. Null if the trade is still open."),
        examples=["155.00", "1.0901", None],
    )
    combo_units: int | None = Field(
        default=None,
        description=(
            "Number of spreads of a COMBO trade that consists only of options: the greatest common divisor of the opened quantities. "
            "Null for other trades and when the legs give no clear net price."
        ),
        examples=[1, 2, None],
    )
    net_entry_price: Decimal | None = Field(
        default=None,
        description=(
            "Net price per spread at which an option spread was opened, calculated from the prices as traded. "
            "Positive is a credit (cash received), negative a debit (cash paid). Null whenever combo_units is null."
        ),
        examples=["0.67", "-4.56", None],
    )
    net_exit_price: Decimal | None = Field(
        default=None,
        description=(
            "Net price per spread at which an option spread was closed, with the same sign as net_entry_price: positive is a credit, negative a debit. "
            "Null while the trade is open or not all contracts are closed. For a closed spread, "
            "(net_entry_price + net_exit_price) * combo_units * multiplier equals the gross pnl."
        ),
        examples=["-0.73", "2.61", "0", None],
    )
    chart_quantity: Decimal | None = Field(
        default=None,
        description="Chart-adjusted quantity derived on read.",
        examples=["10", "3.45", None],
    )
    chart_entry_price: Decimal | None = Field(
        default=None,
        description="Chart-adjusted entry price derived on read.",
        examples=["28.80", "1.44", None],
    )
    chart_exit_price: Decimal | None = Field(
        default=None,
        description="Chart-adjusted exit price derived on read.",
        examples=["35.00", "2.10", None],
    )
    stop_loss: Decimal | None = Field(
        ...,
        description="Stop-loss price level. Null if no stop-loss was set.",
        examples=["148.00", "1.0780", None],
    )
    take_profit: Decimal | None = Field(
        ...,
        description="Take-profit price level. Null if no take-profit was set.",
        examples=["158.00", "1.0950", None],
    )
    opened_at: datetime = Field(
        ...,
        description="Timezone-aware UTC timestamp of when the position was opened.",
        examples=["2024-03-15T09:30:00Z"],
    )
    closed_at: datetime | None = Field(
        ...,
        description=("Timezone-aware UTC timestamp of when the position was closed. Null if the trade is still open."),
        examples=["2024-03-15T15:45:00Z", None],
    )
    pnl: Decimal | None = Field(
        ...,
        description=("Realised profit or loss in account currency. Null if the trade is still open or PnL has not been calculated."),
        examples=["475.00", "-120.50", None],
    )
    net_pnl: Decimal | None = Field(
        default=None,
        description=("Realised net profit or loss in account currency. Null if the trade is still open or PnL has not been calculated."),
        examples=["473.50", "-123.70", None],
    )
    commission: Decimal = Field(
        ...,
        description="Total commission paid for this trade.",
        examples=["1.50", "3.20", "0"],
    )
    journal: str | None = Field(
        ...,
        description=("Free-text journal attached to this trade. Null if no journal entry was added."),
        examples=["Breakout above 50-day MA.", None],
    )
    user_rating: int | None = Field(
        default=None,
        description="Optional user rating for this trade on a 1-5 scale.",
        examples=[1, 3, 5, None],
    )
    tradingview_link: str | None = Field(
        default=None,
        description="Optional link to a TradingView chart.",
        examples=["https://www.tradingview.com/chart/...", None],
    )
    image_urls: list[str] = Field(
        default_factory=list,
        description="Short-lived presigned GET URLs for trade images (expires in 1 hour).",
        examples=[["https://storage.example.com/bucket/key?AWSAccessKeyId=...&Signature=...&Expires=..."]],
    )
    currency: str | None = Field(
        default=None,
        description=("ISO-4217 currency code of the trade (e.g. 'USD'). Null for legacy trades imported before EUR-reporting was added."),
        examples=["USD", None],
    )
    pnl_eur: Decimal | None = Field(
        default=None,
        description=(
            "Realised P&L converted to EUR at the official Bundesbank daily rate on the trade date. Null for open trades or when the rate is unavailable."
        ),
        examples=["432.50", "-98.20", None],
    )
    net_pnl_eur: Decimal | None = Field(
        default=None,
        description=(
            "Realised net P&L converted to EUR at the official Bundesbank daily rate on the trade date. Null for open trades or when the rate is unavailable."
        ),
        examples=["430.50", "-100.20", None],
    )
    playbook_id: uuid.UUID | None = Field(
        default=None,
        description=("UUID of the playbook associated with this trade. Null if no playbook is assigned."),
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6", None],
    )
    playbook_name: str | None = Field(
        default=None,
        description=("Name of the playbook associated with this trade, resolved from the joined playbook relationship. Null if no playbook is assigned."),
        examples=["Breakout long", None],
    )
    account_id: uuid.UUID | None = Field(
        default=None,
        description=("UUID of the broker account this trade belongs to. Null if no account is assigned."),
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6", None],
    )
    portfolio_id: uuid.UUID | None = Field(
        default=None,
        description=("UUID of the portfolio this trade belongs to via its account. Null if no account is assigned."),
        examples=["3fa85f64-5717-4562-b3fc-2c963f66afa6", None],
    )
    account_name: str | None = Field(
        default=None,
        description=("Human-readable name of the broker account, resolved from the joined account relationship. Null if no account is assigned."),
        examples=["Interactive Brokers Main", None],
    )
    account_type: str | None = Field(
        default=None,
        description=("Type of the broker account (e.g. 'ibkr', 'schwab', 'manual'), resolved from the joined account relationship."),
        examples=["ibkr", "schwab", "manual", None],
    )
    taxonomies: list[TaxonomyResponse] = Field(
        default_factory=list,
        description="Taxonomy definitions assigned to this trade.",
    )
    annotations: list[TradeAnnotationResponse] = Field(
        default_factory=list,
        description="Resolved annotation values assigned to this trade.",
    )
    trade_notes: list[TradeNoteRead] = Field(
        default_factory=list,
        description="Psychological and review notes attached to this trade.",
    )
    legs: list[LogicalExecutionRead] = Field(
        default_factory=list,
        description="Execution legs (entry and exit) for this trade.",
    )
    is_manually_edited: bool = Field(
        default=False,
        description=("When True, this trade was manually corrected and will be skipped on subsequent broker re-imports."),
        examples=[False, True],
    )
    has_conflict: bool = Field(
        default=False,
        description=(
            "Aggregated/derived flag — True when the FIFO aggregator detected an unlinked duplicate pair "
            "(an imported leg and an unlinked manual leg sharing symbol, executed_at, direction, quantity, "
            "and price). Surfacing signal only; recomputed on every trade rebuild."
        ),
        examples=[False, True],
    )
    has_unlinked_executions: bool = Field(
        default=False,
        description=("True when at least one broker execution was left unlinked because this protected trade could not absorb it during import."),
        examples=[False, True],
    )
    corporate_action_impact: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "Corporate actions that affect this trade symbol for chart-adjusted display. Each item includes id, symbol, date, ratio, old_conid, and new_conid."
        ),
    )
    created_at: datetime = Field(
        ...,
        description="UTC timestamp of when this record was inserted into the database.",
        examples=["2024-03-15T09:30:01Z"],
    )
    updated_at: datetime = Field(
        ...,
        description="UTC timestamp of the most recent update to this record.",
        examples=["2024-03-15T15:45:02Z"],
    )

    @field_serializer("net_entry_price", "net_exit_price", when_used="json")
    def _serialize_net_price(self, value: Decimal | None) -> str | None:
        """Write the price without an exponent, which ``str`` would use for very small values."""
        return None if value is None else f"{value:f}"

    @model_validator(mode="before")
    @classmethod
    def _normalize_is_combo(cls, data: Any) -> Any:
        """Backfill missing/NULL derived booleans to False."""
        if isinstance(data, dict):
            if data.get("is_combo") is None:
                data["is_combo"] = False
            if data.get("has_unlinked_executions") is None:
                data["has_unlinked_executions"] = False
            return data

        if getattr(data, "is_combo", None) is None:
            with contextlib.suppress(Exception):
                data.__dict__["is_combo"] = False
        if getattr(data, "has_unlinked_executions", None) is None:
            with contextlib.suppress(Exception):
                data.__dict__["has_unlinked_executions"] = False
        return data

    @model_validator(mode="before")
    @classmethod
    def _resolve_playbook_name(cls, data: Any) -> Any:
        """Populate ``playbook_name`` from the ORM ``playbook`` relationship.

        When constructing from an ORM instance (``from_attributes=True``), the
        ``playbook`` attribute may be an eagerly-loaded
        :class:`~app.models.playbook.Playbook` object.  This validator extracts
        its ``name`` so callers do not need to issue a separate query.

        Also populates ``account_name`` and ``account_type`` from the ORM
        ``account`` relationship when present.

        Args:
            data: Raw input data — either a dict or an ORM instance.

        Returns:
            The (possibly augmented) input data.
        """
        if not isinstance(data, dict):
            # Resolve playbook name.
            playbook = getattr(data, "playbook", None)
            if playbook is not None and getattr(data, "playbook_name", None) is None:
                with contextlib.suppress(Exception):
                    data.__dict__["playbook_name"] = playbook.name

            # Resolve account name + type.
            account = getattr(data, "account", None)
            if account is not None:
                if getattr(data, "account_name", None) is None:
                    with contextlib.suppress(Exception):
                        data.__dict__["account_name"] = account.name
                if getattr(data, "account_type", None) is None:
                    with contextlib.suppress(Exception):
                        raw_type = account.type
                        # AccountType is a StrEnum — .value gives the string
                        data.__dict__["account_type"] = raw_type.value if hasattr(raw_type, "value") else str(raw_type)
                if getattr(data, "portfolio_id", None) is None:
                    with contextlib.suppress(Exception):
                        data.__dict__["portfolio_id"] = account.portfolio_id

            if "taxonomy_assignments" in data.__dict__ and "taxonomies" not in data.__dict__:
                with contextlib.suppress(Exception):
                    data.__dict__["taxonomies"] = [
                        assignment.taxonomy for assignment in data.__dict__["taxonomy_assignments"] if getattr(assignment, "taxonomy", None) is not None
                    ]

            if "annotation_assignments" in data.__dict__ and "annotations" not in data.__dict__:
                with contextlib.suppress(Exception):
                    resolved_annotations: list[dict[str, Any]] = []
                    for assignment in data.__dict__["annotation_assignments"]:
                        definition = getattr(assignment, "annotation_definition", None)
                        if definition is None:
                            continue
                        resolved_value: Any = assignment.value_int
                        if resolved_value is None:
                            resolved_value = assignment.value_float
                        if resolved_value is None:
                            resolved_value = assignment.value_bool
                        if resolved_value is None:
                            resolved_value = assignment.value_string
                        resolved_annotations.append(
                            {
                                "annotation_definition_id": definition.id,
                                "name": definition.name,
                                "type": definition.type,
                                "scope": definition.scope,
                                "icon_identifier": definition.icon_identifier,
                                "value": resolved_value,
                            }
                        )
                    data.__dict__["annotations"] = resolved_annotations

            # Map logical_executions to legs (only if already loaded).
            # Use __dict__ to avoid triggering lazy-load of the relationship.
            if "logical_executions" in data.__dict__ and "legs" not in data.__dict__:
                with contextlib.suppress(Exception):
                    data.__dict__["legs"] = data.__dict__["logical_executions"]
        return data

    @model_validator(mode="after")
    def _derive_chart_basis_and_corporate_action_impact(self) -> "TradeRead":
        return self.derive_chart_basis_and_corporate_action_impact()

    def derive_chart_basis_and_corporate_action_impact(self) -> "TradeRead":
        # NOTE: `corporate_action_impact` is intentionally left untouched here.
        # It defaults to `[]` (see field definition) and is populated by
        # `TradeService._derive_corporate_action_impact`. This validator runs
        # on every Pydantic (re-)validation pass — including when a TradeRead
        # instance is nested inside `CursorPage[TradeRead]` or
        # `ResponseEnvelope[...]` constructors — so resetting the field here
        # would silently wipe out the service-computed value on serialization.
        if self.is_combo:
            self.chart_quantity = self.quantity
            self.chart_entry_price = self.entry_price
            self.chart_exit_price = self.exit_price
            return self

        if not self.legs:
            self.chart_quantity = self.quantity
            self.chart_entry_price = self.entry_price
            self.chart_exit_price = self.exit_price
            return self

        entry_qty = Decimal("0")
        entry_cost = Decimal("0")
        exit_qty = Decimal("0")
        exit_cost = Decimal("0")

        for leg in self.legs:
            is_entry = leg.direction == self.direction
            if is_entry:
                entry_qty += leg.quantity
                entry_cost += leg.price * leg.quantity
            else:
                exit_qty += leg.quantity
                exit_cost += leg.price * leg.quantity

        self.chart_quantity = entry_qty if entry_qty > 0 else self.quantity
        self.chart_entry_price = entry_cost / entry_qty if entry_qty > 0 else self.entry_price
        self.chart_exit_price = exit_cost / exit_qty if exit_qty > 0 else self.exit_price

        return self

    @model_validator(mode="after")
    def _resolve_image_urls(self, info: ValidationInfo) -> "TradeRead":
        context = info.context if isinstance(info.context, dict) else None
        storage_service = context.get("storage_service") if context else None
        if storage_service is None or not self.image_urls:
            return self
        self.image_urls = [
            storage_service.generate_presigned_get_url(
                storage_ref=storage_ref,
                expires_in=settings.storage_presigned_get_ttl_seconds,
            )
            for storage_ref in self.image_urls
        ]
        return self


# ─── Filter / Sort schemas ────────────────────────────────────────────────────


class TradeFilterParams(BaseModel):
    """Query parameters for filtering the trade list.

    All fields are optional. When multiple filters are provided,
    they are combined with AND logic.

    Attributes:
        symbols: List of symbols to include (case-insensitive partial match).
        excluded_symbols: List of symbols to exclude (case-insensitive partial match).
        direction: Filter by LONG or SHORT.
        asset_classes: Filter by asset classes.
        taxonomy_ids: Filter by taxonomy UUIDs.
        taxonomy_filter_mode: AND or OR logic when multiple taxonomy_ids are given.
        playbook_id: Filter by playbook UUID.
        opened_at_from: Filter trades opened at or after this datetime.
        opened_at_to: Filter trades opened at or before this datetime.
        pnl_positive: ``True`` for winners (pnl > 0), ``False`` for losers.
        status: ``'open'`` for trades without a close date, ``'closed'`` for
            trades that have been closed.
        account_id: Filter trades by broker account UUID.
        hour_of_day: Filter by UTC hour of ``opened_at`` (0–23).
        day_of_week: Filter by ISO day of week of ``opened_at``
            (0 = Monday, …, 6 = Sunday).
        is_combo: Filter trades by whether they are combos.
    """

    symbols: list[str] | None = Field(
        default=None,
        description="List of symbols to include (case-insensitive partial match).",
    )
    excluded_symbols: list[str] | None = Field(
        default=None,
        description="List of symbols to exclude (case-insensitive partial match).",
    )
    direction: Direction | None = Field(
        default=None,
        description="Filter by LONG or SHORT",
    )
    asset_classes: list[AssetClass] | None = Field(
        default=None,
        description="Filter by asset classes",
    )
    taxonomy_ids: list[uuid.UUID] | None = Field(
        default=None,
        description="Filter by taxonomy UUIDs",
    )
    taxonomy_filter_mode: Literal["and", "or"] = Field(
        default="and",
        description="AND or OR logic for taxonomy filter",
    )
    playbook_id: uuid.UUID | None = Field(
        default=None,
        description="Filter by playbook UUID",
    )
    position_id: uuid.UUID | None = Field(
        default=None,
        description="Filter by shared business-position UUID.",
    )
    is_combo: bool | None = Field(
        default=None,
        description="Filter trades by combo status.",
    )
    opened_at_from: datetime | None = Field(
        default=None,
        description=("Filter trades opened at or after this datetime (timezone-aware)"),
    )
    opened_at_to: datetime | None = Field(
        default=None,
        description=("Filter trades opened at or before this datetime (timezone-aware)"),
    )
    closed_at_from: datetime | None = Field(
        default=None,
        description=("Filter trades closed at or after this datetime (timezone-aware)"),
    )
    closed_at_to: datetime | None = Field(
        default=None,
        description=("Filter trades closed at or before this datetime (timezone-aware)"),
    )
    pnl_positive: bool | None = Field(
        default=None,
        description="True = winners (pnl > 0), False = losers (pnl <= 0)",
    )
    status: Literal["open", "closed"] | None = Field(
        default=None,
        description=("'open' = trades without a close date (closed_at IS NULL), 'closed' = trades that have been closed (closed_at IS NOT NULL)."),
    )
    account_id: uuid.UUID | None = Field(
        default=None,
        description="Filter trades by broker account UUID.",
    )
    hour_of_day: int | None = Field(
        default=None,
        ge=0,
        le=23,
        description="Filter trades by UTC hour of opened_at (0–23).",
    )
    day_of_week: int | None = Field(
        default=None,
        ge=0,
        le=6,
        description=("Filter trades by ISO day of week of opened_at: 0 = Monday, 1 = Tuesday, …, 6 = Sunday."),
    )
    annotation_filters: list[AnnotationFilterItem] | None = Field(
        default=None,
        description="Annotation-based filter conditions.",
    )
    execution_state: list[Literal["manual", "edited", "imported"]] | None = Field(
        default=None,
        description=(
            "Filter trades by linked execution state. manual=origin manual, edited=user_modified true, imported=origin imported with user_modified false."
        ),
    )
    has_unlinked_executions: bool | None = Field(
        default=None,
        description="Filter trades by whether they have unlinked protected executions.",
    )

    @field_validator(
        "opened_at_from",
        "opened_at_to",
        "closed_at_from",
        "closed_at_to",
        mode="before",
    )
    @classmethod
    def require_timezone(cls, value: object) -> object:
        """Reject naive datetimes — all timestamps must carry timezone info.

        Args:
            value: Raw datetime value from the request payload.

        Returns:
            The original value unchanged if it is timezone-aware or not a datetime.

        Raises:
            ValueError: If the supplied ``datetime`` has no ``tzinfo``.
        """
        if isinstance(value, datetime) and value.tzinfo is None:
            raise ValueError("Datetime must be timezone-aware (include UTC offset).")
        return value


class TradeSortField(StrEnum):
    """Sortable fields for the trade list."""

    symbol = "symbol"
    direction = "direction"
    asset_class = "asset_class"
    entry_price = "entry_price"
    exit_price = "exit_price"
    pnl = "pnl"
    quantity = "quantity"
    opened_at = "opened_at"
    closed_at = "closed_at"


class TradeSortParams(BaseModel):
    """Query parameters for sorting the trade list.

    Attributes:
        sort_by: The field to sort by. Defaults to ``opened_at``.
        sort_dir: Sort direction — ``"asc"`` or ``"desc"``. Defaults to ``"desc"``.
    """

    sort_by: TradeSortField = Field(
        default=TradeSortField.opened_at,
        description="Field to sort by",
    )
    sort_dir: Literal["asc", "desc"] = Field(
        default="desc",
        description="Sort direction",
    )


# ─── Bulk operation schemas ───────────────────────────────────────────────────


class BulkDeleteRequest(BaseModel):
    """Request body for bulk deletion of trades.

    Attributes:
        trade_ids: UUIDs of trades to delete (1–100).
    """

    trade_ids: list[uuid.UUID] = Field(
        ...,
        min_length=1,
        max_length=100,
        description="UUIDs of trades to delete (1–100)",
    )


class BulkTaxonomyMode(StrEnum):
    """Mode for bulk taxonomy assignment."""

    add = "add"
    remove = "remove"


class BulkAssignTaxonomiesRequest(BaseModel):
    """Request body for bulk taxonomy assignment/removal.

    Attributes:
        trade_ids: UUIDs of trades to update.
        taxonomy_ids: UUIDs of taxonomies to add or remove.
        mode: ``'add'`` to add taxonomies, ``'remove'`` to remove them.
    """

    trade_ids: list[uuid.UUID] = Field(
        ...,
        min_length=1,
        max_length=100,
        description="UUIDs of trades to update",
    )
    taxonomy_ids: list[uuid.UUID] = Field(
        ...,
        min_length=1,
        max_length=20,
        description="UUIDs of taxonomies to add or remove",
    )
    mode: BulkTaxonomyMode = Field(
        ...,
        description="'add' to add taxonomies, 'remove' to remove them",
    )


class BulkAssignPlaybookRequest(BaseModel):
    """Request body for bulk playbook assignment.

    Attributes:
        trade_ids: UUIDs of trades to update.
        playbook_id: UUID of playbook to assign, or ``None`` to unassign.
    """

    trade_ids: list[uuid.UUID] = Field(
        ...,
        min_length=1,
        max_length=100,
        description="UUIDs of trades to update",
    )
    playbook_id: uuid.UUID | None = Field(
        default=None,
        description="UUID of playbook to assign, or null to unassign",
    )


class BulkDeleteResponse(BaseModel):
    """Response for bulk delete operations.

    Attributes:
        deleted_count: Number of trades actually deleted.
    """

    deleted_count: int = Field(
        ...,
        description="Number of trades actually deleted",
    )


class BulkUpdateResponse(BaseModel):
    """Response for bulk update operations.

    Attributes:
        updated_count: Number of trades actually updated.
    """

    updated_count: int = Field(
        ...,
        description="Number of trades actually updated",
    )


class MergeTradesRequest(BaseModel):
    """Payload for merging multiple trades into a single trade.

    Attributes:
        trade_ids: List of UUIDs of the trades to merge. Must contain 2 to 10 UUIDs.
    """

    trade_ids: list[uuid.UUID] = Field(
        ...,
        min_length=2,
        max_length=10,
        description="UUIDs of trades to merge (2-10)",
    )
