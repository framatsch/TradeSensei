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


"""Pure parser for SnapTrade ``transactions`` payloads (no DB, no HTTP).

The envelope is ``{"format": "snaptrade.transactions", "snaptrade_account_id":
..., "transactions": [<raw Activity objects>]}``. ``aggregator.py`` is not
changed: closing legs carry ``open_close='C'`` and ``pnl=0``.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Final
from zoneinfo import ZoneInfo

from app.core.exceptions import ImportParseError
from app.models.trade import AssetClass, Direction
from app.schemas.broker_raw_transaction import BrokerRawTransactionCreate
from app.schemas.corporate_action import CorporateActionCreateRequest
from app.utils.occ import parse_occ_option
from app.utils.parsers.base import BrokerParser
from app.utils.raw_identity import normalized_decimal

logger = logging.getLogger(__name__)

SNAPTRADE_ENVELOPE_FORMAT: Final = "snaptrade.transactions"
_BROKER_TYPE: Final = "snaptrade"
_FINGERPRINT_LENGTH: Final = 32
_END_OF_DAY: Final = time(23, 59, 59)
_UNTIMED_CLOSE_OFFSET: Final = timedelta(seconds=1)
_US_EASTERN: Final = ZoneInfo("America/New_York")
_EXACT_PRICE_TOLERANCE: Final = Decimal("0.0001")
_PENNY_PRICE_TOLERANCE: Final = Decimal("0.01")
_UNFILLED_ORDER_STATUSES: Final = frozenset({"CANCELED", "CANCELLED", "REJECTED", "FAILED", "EXPIRED", "PENDING", "OPEN", "QUEUED", "NEW", "ACCEPTED"})
_ORDER_ACTION_DIRECTIONS: Final[dict[str, Direction]] = {
    "BUY": Direction.LONG,
    "BUY_TO_OPEN": Direction.LONG,
    "BUY_TO_CLOSE": Direction.LONG,
    "BUY_TO_COVER": Direction.LONG,
    "SELL": Direction.SHORT,
    "SELL_SHORT": Direction.SHORT,
    "SELL_TO_OPEN": Direction.SHORT,
    "SELL_TO_CLOSE": Direction.SHORT,
}

# type -> (direction, open_close, pnl_is_zero)
_TRADE_TYPES: Final[dict[str, tuple[Direction, str | None, bool]]] = {
    "BUY": (Direction.LONG, None, False),
    "SELL": (Direction.SHORT, "C", True),
    "SELL_SHORT": (Direction.SHORT, "O", False),
    "BUY_TO_COVER": (Direction.LONG, "C", True),
    "BUY_TO_OPEN": (Direction.LONG, "O", False),
    "SELL_TO_OPEN": (Direction.SHORT, "O", False),
    "BUY_TO_CLOSE": (Direction.LONG, "C", True),
    "SELL_TO_CLOSE": (Direction.SHORT, "C", True),
}
_LIFECYCLE_TYPES: Final = frozenset({"OPTIONEXPIRATION", "OPTIONASSIGNMENT", "OPTIONEXERCISE"})
_NON_TRADE_TYPES: Final = frozenset(
    {
        "DIVIDEND",
        "SUBSTITUTE_DIVIDEND",
        "STOCK_DIVIDEND",
        "REI",
        "CONTRIBUTION",
        "WITHDRAWAL",
        "INTEREST",
        "FEE",
        "TAX",
        "TRANSFER",
        "ADJUSTMENT",
    }
)
_NON_TRADE_PREFIXES: Final = ("CAPITAL_GAINS", "EXTERNAL_ASSET_TRANSFER")
_EQUITY_KINDS: Final = frozenset({"stock", "etf", "adr", "cef", "preferred_stock", "mutualfund"})
_CRYPTO_CODES: Final = frozenset({"BTC", "ETH", "USDT", "USDC", "SOL", "DOGE", "XRP", "LTC"})
_CURRENCY_LENGTH: Final = 3


@dataclass(slots=True)
class _OrderFill:
    executed_at: datetime
    utc_date: date
    eastern_date: date
    canonical_symbol: str
    direction: Direction
    quantity: Decimal
    price: Decimal | None
    used: bool = False


def decode_snaptrade_payload(content: bytes) -> dict[str, object]:
    """Decode and validate the SnapTrade envelope.

    Raises:
        ImportParseError: If the payload is not a valid envelope.
    """
    try:
        payload = json.loads(content.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise ImportParseError("SnapTrade JSON file is not valid UTF-8 text.") from exc
    except json.JSONDecodeError as exc:
        raise ImportParseError(f"Invalid SnapTrade JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ImportParseError("SnapTrade JSON payload must be a top-level object.")
    if payload.get("format") != SNAPTRADE_ENVELOPE_FORMAT:
        raise ImportParseError(f"SnapTrade JSON payload must have format '{SNAPTRADE_ENVELOPE_FORMAT}'.")
    account_id = payload.get("snaptrade_account_id")
    if not isinstance(account_id, str) or not account_id.strip():
        raise ImportParseError("SnapTrade JSON payload is missing 'snaptrade_account_id'.")
    if not isinstance(payload.get("transactions"), list):
        raise ImportParseError("SnapTrade JSON payload must include a 'transactions' array.")
    if payload.get("orders") is not None and not isinstance(payload.get("orders"), list):
        raise ImportParseError("SnapTrade JSON payload 'orders' must be an array.")
    return payload


class SnapTradeJSONParser(BrokerParser):
    """Parse SnapTrade activities into broker raw transactions."""

    def __init__(self) -> None:
        self.warnings: list[str] = []

    def parse_raw(
        self,
        content: bytes,
        filename: str,
    ) -> tuple[list[BrokerRawTransactionCreate], list[CorporateActionCreateRequest]]:
        """Parse the envelope; skipped rows become warnings (or are skipped silently)."""
        del filename
        self.warnings = []
        payload = decode_snaptrade_payload(content)
        transactions = payload["transactions"]
        assert isinstance(transactions, list)
        order_fills = _extract_order_fills(payload.get("orders"))

        records: list[BrokerRawTransactionCreate] = []
        fingerprint_counts: Counter[str] = Counter()
        split_seen: set[tuple[str, str]] = set()

        for idx, txn in enumerate(transactions, start=1):
            if not isinstance(txn, dict):
                self._warn(f"SnapTrade transaction {idx}: skipped - expected object entry.")
                continue
            txn_type = str(txn.get("type") or "").strip().upper()
            if txn_type in _NON_TRADE_TYPES or txn_type.startswith(_NON_TRADE_PREFIXES):
                continue
            if txn_type == "SPLIT":
                self._warn_split(txn, split_seen)
                continue
            if txn_type not in _TRADE_TYPES and txn_type not in _LIFECYCLE_TYPES:
                self._warn(f"SnapTrade transaction {idx}: skipped - unsupported type '{txn_type or 'UNKNOWN'}'.")
                continue
            try:
                record = self._build_record(txn, txn_type, fingerprint_counts, order_fills)
            except (KeyError, ValueError, InvalidOperation) as exc:
                self._warn(f"SnapTrade transaction {txn.get('transaction_id') or idx}: skipped - could not parse record ({exc}).")
                continue
            if record is not None:
                records.append(record)
        return records, []

    def _warn(self, message: str) -> None:
        logger.warning(message)
        self.warnings.append(message)

    def _warn_split(self, txn: dict[str, object], seen: set[tuple[str, str]]) -> None:
        instrument = txn.get("instrument")
        symbol = _symbol_of(instrument) if isinstance(instrument, dict) else None
        day = str(txn.get("date") or "")[:10]
        key = (symbol or "?", day)
        if key in seen:
            return
        seen.add(key)
        self._warn(f"SnapTrade split detected for {key[0]} on {day} — add a corporate action manually.")

    def _build_record(
        self,
        txn: dict[str, object],
        txn_type: str,
        fingerprint_counts: Counter[str],
        order_fills: list[_OrderFill],
    ) -> BrokerRawTransactionCreate | None:
        instrument = txn.get("instrument")
        if not isinstance(instrument, dict):
            self._warn(f"SnapTrade {txn_type} skipped - missing instrument (transaction_id={txn.get('transaction_id')}).")
            return None
        kind = str(instrument.get("kind") or "").lower()
        if kind not in _EQUITY_KINDS and kind != "option":
            self._warn(f"SnapTrade instrument kind '{kind or 'unknown'}' not supported; transaction skipped.")
            return None
        currency = _currency_of(txn.get("priced_in"))
        if currency is None:
            self._warn(f"SnapTrade {txn_type} skipped - missing or non-fiat currency (transaction_id={txn.get('transaction_id')}).")
            return None

        units = _decimal(txn.get("units"))
        fee = abs(_decimal(txn.get("fee")) or Decimal("0"))
        is_lifecycle = txn_type in _LIFECYCLE_TYPES
        raw_date = str(txn.get("date") or "")

        if is_lifecycle:
            if units is None or units == 0:
                self._warn(f"SnapTrade {txn_type} skipped - missing units (transaction_id={txn.get('transaction_id')}).")
                return None
            direction = Direction.SHORT if units < 0 else Direction.LONG
            open_close: str | None = "C"
            pnl: Decimal | None = Decimal("0")
            price = Decimal("0")
            executed_at = _parse_datetime(raw_date, end_of_day_if_midnight=True)
        else:
            direction, open_close, zero_pnl = _TRADE_TYPES[txn_type]
            pnl = Decimal("0") if zero_pnl else None
            raw_price = _decimal(txn.get("price"))
            if units is None or raw_price is None:
                raise ValueError("missing units or price")
            price = abs(raw_price)
            executed_at = _parse_datetime(raw_date, end_of_day_if_midnight=False)

        assert units is not None
        quantity = abs(units)
        symbol, asset_class, strike, expiry, option_type, multiplier = _instrument_fields(instrument, kind)
        if not is_lifecycle and _is_untimed(executed_at):
            enriched = _match_order_timestamp(
                order_fills,
                txn_date=executed_at.date(),
                symbol=symbol,
                direction=direction,
                quantity=quantity,
                price=price,
            )
            if enriched is not None:
                executed_at = enriched
            elif open_close == "C":
                # Brokers like Schwab report only the trade date (00:00:00Z). The aggregator keeps input order on
                # equal timestamps, so a same-day closing leg could be processed before its opening leg and become
                # an orphan close. Sort untimed closes just after untimed opens.
                executed_at += _UNTIMED_CLOSE_OFFSET

        native_id = txn.get("transaction_id")
        if native_id is not None and str(native_id).strip():
            raw_id = f"{_BROKER_TYPE}:{str(native_id).strip()}"
        else:
            fingerprint = _fingerprint(txn, symbol)
            ordinal = fingerprint_counts[fingerprint]
            fingerprint_counts[fingerprint] += 1
            raw_id = f"{_BROKER_TYPE}:f:{fingerprint}:{ordinal}"

        return BrokerRawTransactionCreate(
            id=raw_id,
            broker_type=_BROKER_TYPE,
            symbol=symbol,
            asset_class=asset_class,
            direction=direction,
            quantity=quantity,
            price=price,
            commission=fee,
            executed_at=executed_at,
            pnl=pnl,
            currency=currency,
            multiplier=multiplier,
            open_close=open_close,
            strike=strike,
            expiry=expiry,
            option_type=option_type,
            order_id=None,
            net_cash=_decimal(txn.get("amount")),
            is_mixed_execution=False,
            raw_data=txn,
        )


def _extract_symbol_text(value: object, *dict_keys: str) -> str | None:
    if isinstance(value, dict):
        for key in dict_keys:
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip().upper()
        return None
    if isinstance(value, str) and value.strip():
        return value.strip().upper()
    return None


def _symbol_of(instrument: dict[str, object]) -> str | None:
    return _extract_symbol_text(instrument.get("symbol"), "symbol", "raw_symbol")


def _canonical_symbol(symbol: str) -> str:
    return "".join(symbol.strip().upper().split())


def _order_symbol(obj: dict[str, object]) -> str | None:
    instrument = obj.get("instrument")
    if isinstance(instrument, dict):
        sym = _symbol_of(instrument)
        if sym is not None:
            return sym
    for field, keys in (
        ("option_symbol", ("ticker", "symbol", "raw_symbol")),
        ("universal_symbol", ("symbol", "raw_symbol")),
        ("symbol", ("symbol", "raw_symbol")),
    ):
        sym = _extract_symbol_text(obj.get(field), *keys)
        if sym is not None:
            return sym
    return None


def _parse_order_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = _parse_datetime(value.strip(), end_of_day_if_midnight=False)
    except ValueError:
        return None
    return None if _is_untimed(parsed) else parsed


def _order_fill_quantity(source: dict[str, object]) -> Decimal | None:
    try:
        if "filled_quantity" in source and source.get("filled_quantity") is not None:
            qty = _decimal(source.get("filled_quantity"))
        else:
            qty = _decimal(source.get("total_quantity"))
    except InvalidOperation:
        return None
    if qty is None or qty <= 0:
        return None
    return qty


def _order_fill_price(source: dict[str, object]) -> Decimal | None:
    raw = source.get("execution_price")
    if raw is None:
        raw = source.get("price")
    try:
        parsed = _decimal(raw)
    except InvalidOperation:
        return None
    return abs(parsed) if parsed is not None else None


def _build_order_fill(
    source: dict[str, object],
    fallback_ts: datetime | None,
    fallback_symbol: str | None = None,
) -> _OrderFill | None:
    ts = _parse_order_timestamp(source.get("time_executed")) or fallback_ts
    if ts is None:
        return None
    direction = _ORDER_ACTION_DIRECTIONS.get(str(source.get("action") or "").strip().upper())
    if direction is None:
        return None
    symbol = _order_symbol(source) or fallback_symbol
    if symbol is None:
        return None
    quantity = _order_fill_quantity(source)
    if quantity is None:
        return None
    return _OrderFill(
        executed_at=ts,
        utc_date=ts.date(),
        eastern_date=ts.astimezone(_US_EASTERN).date(),
        canonical_symbol=_canonical_symbol(symbol),
        direction=direction,
        quantity=quantity,
        price=_order_fill_price(source),
    )


def _extract_order_fills(orders_obj: object) -> list[_OrderFill]:
    """Extract executed intraday fills from SnapTrade v2/v1 order records."""
    if not isinstance(orders_obj, list):
        return []
    fills: list[_OrderFill] = []
    for order in orders_obj:
        if not isinstance(order, dict):
            continue
        status = str(order.get("status") or "").strip().upper()
        if status in _UNFILLED_ORDER_STATUSES:
            continue
        order_ts = _parse_order_timestamp(order.get("time_executed"))
        legs = order.get("legs")
        if isinstance(legs, list) and legs:
            fallback_symbol = _order_symbol(order) if len(legs) == 1 else None
            for leg in legs:
                if not isinstance(leg, dict):
                    continue
                fill = _build_order_fill(leg, order_ts, fallback_symbol)
                if fill is not None:
                    fills.append(fill)
        else:
            fill = _build_order_fill(order, order_ts)
            if fill is not None:
                fills.append(fill)
    fills.sort(key=lambda f: f.executed_at)
    return fills


def _pick_candidate(candidates: list[_OrderFill], txn_date: date) -> _OrderFill | None:
    for fill in candidates:
        if fill.utc_date == txn_date:
            return fill
    return candidates[0] if candidates else None


def _match_order_timestamp(
    fills: list[_OrderFill],
    *,
    txn_date: date,
    symbol: str,
    direction: Direction,
    quantity: Decimal,
    price: Decimal,
) -> datetime | None:
    """Match an untimed transaction 1:1 to an executed order fill's timestamp."""
    canonical = _canonical_symbol(symbol)
    candidates = [
        fill
        for fill in fills
        if not fill.used
        and fill.canonical_symbol == canonical
        and fill.direction == direction
        and fill.quantity == quantity
        and txn_date in (fill.utc_date, fill.eastern_date)
    ]
    if not candidates:
        return None

    exact = [f for f in candidates if f.price is not None and abs(f.price - price) <= _EXACT_PRICE_TOLERANCE]
    chosen = _pick_candidate(exact, txn_date)
    if chosen is None:
        penny = [f for f in candidates if f.price is not None and abs(f.price - price) <= _PENNY_PRICE_TOLERANCE]
        chosen = _pick_candidate(penny, txn_date)
    if chosen is None:
        priceless = [f for f in candidates if f.price is None]
        if len(priceless) == 1:
            chosen = priceless[0]
    if chosen is None:
        return None
    chosen.used = True
    return chosen.executed_at


def _instrument_fields(
    instrument: dict[str, object],
    kind: str,
) -> tuple[str, AssetClass, Decimal | None, date | None, str | None, int]:
    symbol = _symbol_of(instrument)
    if symbol is None:
        raise ValueError("missing instrument symbol")
    if kind != "option":
        return symbol, AssetClass.EQUITY, None, None, None, 1

    occ_strike, occ_expiry, occ_type = parse_occ_option(symbol)
    strike = _decimal(instrument.get("strike_price"))
    expiry_raw = instrument.get("expiration_date")
    expiry = date.fromisoformat(str(expiry_raw)[:10]) if expiry_raw else occ_expiry
    raw_type = str(instrument.get("option_type") or "").strip().upper()
    option_type = {"CALL": "C", "PUT": "P", "C": "C", "P": "P"}.get(raw_type, occ_type)
    multiplier_raw = _decimal(instrument.get("multiplier"))
    multiplier = int(multiplier_raw) if multiplier_raw is not None and multiplier_raw > 0 else 100
    return symbol, AssetClass.OPTION, strike if strike is not None else occ_strike, expiry, option_type, multiplier


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool) or value == "":
        return None
    return Decimal(str(value))


def _currency_of(priced_in: object) -> str | None:
    code: object = priced_in.get("code") if isinstance(priced_in, dict) else priced_in
    if not isinstance(code, str):
        return None
    code = code.strip().upper()
    if len(code) != _CURRENCY_LENGTH or not code.isalpha() or code in _CRYPTO_CODES:
        return None
    return code


def _parse_datetime(value: str, *, end_of_day_if_midnight: bool) -> datetime:
    if not value:
        raise ValueError("missing date")
    date_only = len(value) == len("YYYY-MM-DD")
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    parsed = parsed.astimezone(UTC)
    if end_of_day_if_midnight and (date_only or parsed.timetz().replace(tzinfo=None) == time(0, 0, 0)):
        return datetime.combine(parsed.date(), _END_OF_DAY, tzinfo=UTC)
    return parsed


def _is_untimed(value: datetime) -> bool:
    return value.timetz().replace(tzinfo=None) == time(0, 0, 0)


def _fingerprint(txn: dict[str, object], symbol: str) -> str:
    """Hash the raw ``date`` plus the immutable fill fields."""
    values = [
        str(txn.get("date") or ""),
        str(txn.get("type") or "").upper(),
        symbol,
        _normalized(txn.get("units")),
        _normalized(txn.get("price")),
        _normalized(txn.get("amount")),
        _normalized(txn.get("fee")),
    ]
    return hashlib.sha256(json.dumps(values, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()[:_FINGERPRINT_LENGTH]


def _normalized(value: object) -> str:
    parsed = _decimal(value)
    return "" if parsed is None else normalized_decimal(parsed)
