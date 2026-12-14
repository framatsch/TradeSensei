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


"""Unit tests for the SnapTrade transactions parser.

Fixtures are synthetic: they follow the documented ``Activity`` schema, not
captured broker responses.
"""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from app.core.exceptions import ImportParseError
from app.models.trade import AssetClass, Direction
from app.utils.parsers.snaptrade_json import SnapTradeJSONParser

pytestmark = pytest.mark.unit

OCC = "AAPL  261218P00200000"


def _payload(*txns: dict[str, Any], orders: list[dict[str, Any]] | None = None) -> bytes:
    body: dict[str, Any] = {"format": "snaptrade.transactions", "snaptrade_account_id": "acc-1", "transactions": list(txns)}
    if orders is not None:
        body["orders"] = orders
    return json.dumps(body).encode()


def _stock(tid: str | None, typ: str, units: str, price: str, when: str = "2026-12-01T15:00:00Z", fee: str = "1") -> dict[str, Any]:
    return {
        "transaction_id": tid,
        "type": typ,
        "date": when,
        "instrument": {"kind": "stock", "symbol": "AAPL"},
        "priced_in": {"code": "USD"},
        "units": units,
        "price": price,
        "amount": "0",
        "fee": fee,
    }


def _option(tid: str | None, typ: str, units: str, price: str, when: str, multiplier: str = "100", fee: str = "0.65") -> dict[str, Any]:
    return {
        "transaction_id": tid,
        "type": typ,
        "date": when,
        "instrument": {
            "kind": "option",
            "symbol": OCC,
            "option_type": "PUT",
            "strike_price": "200",
            "expiration_date": "2026-12-18",
            "multiplier": multiplier,
            "underlying": "AAPL",
        },
        "priced_in": {"code": "USD"},
        "units": units,
        "price": price,
        "amount": "-65",
        "fee": fee,
    }


def _parse(*txns: dict[str, Any], orders: list[dict[str, Any]] | None = None) -> tuple[list[Any], list[str]]:
    parser = SnapTradeJSONParser()
    records, _ = parser.parse_raw(_payload(*txns, orders=orders), "x.json")
    return records, parser.warnings


def _v2_order(
    action: str,
    symbol: str,
    qty: str,
    price: str | None,
    time_executed: str | None,
    *,
    status: str = "EXECUTED",
    time_placed: str | None = None,
    leg_time_executed: str | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "time_placed": time_placed,
        "time_executed": time_executed,
        "legs": [
            {
                "action": action,
                "filled_quantity": qty,
                "total_quantity": qty,
                "execution_price": price,
                "time_executed": leg_time_executed,
                "instrument": {"symbol": symbol},
            }
        ],
    }


def test_long_stock_round_trip() -> None:
    records, warnings = _parse(_stock("1", "BUY", "10", "100"), _stock("2", "SELL", "-10", "110"))
    assert warnings == []
    buy, sell = records
    assert (buy.direction, buy.open_close, buy.pnl) == (Direction.LONG, None, None)
    assert (sell.direction, sell.open_close, sell.pnl) == (Direction.SHORT, "C", Decimal("0"))
    assert sell.quantity == Decimal("10")
    assert buy.id == "snaptrade:1"
    assert buy.asset_class == AssetClass.EQUITY
    assert buy.commission == Decimal("1")


def test_short_equity_round_trip() -> None:
    records, _ = _parse(_stock("1", "SELL_SHORT", "-5", "50"), _stock("2", "BUY_TO_COVER", "5", "45"))
    assert (records[0].direction, records[0].open_close, records[0].pnl) == (Direction.SHORT, "O", None)
    assert (records[1].direction, records[1].open_close, records[1].pnl) == (Direction.LONG, "C", Decimal("0"))


def test_short_put_open_close_and_mini_multiplier() -> None:
    records, _ = _parse(
        _option("1", "SELL_TO_OPEN", "-1", "2.5", "2026-12-01T15:00:00Z"),
        _option("2", "BUY_TO_CLOSE", "1", "1.0", "2026-12-02T15:00:00Z", multiplier="10"),
    )
    opened, closed = records
    assert opened.asset_class == AssetClass.OPTION
    assert opened.symbol == OCC
    assert (opened.option_type, opened.strike, opened.expiry) == ("P", Decimal("200"), date(2026, 12, 18))
    assert (opened.direction, opened.open_close) == (Direction.SHORT, "O")
    assert opened.multiplier == 100
    assert closed.multiplier == 10
    assert (closed.direction, closed.open_close, closed.pnl) == (Direction.LONG, "C", Decimal("0"))


def test_expiration_is_price_zero_close_preserving_fee() -> None:
    records, _ = _parse(_option("1", "OPTIONEXPIRATION", "1", "0", "2026-12-18", fee="0"))
    rec = records[0]
    assert (rec.price, rec.commission, rec.open_close, rec.pnl) == (Decimal("0"), Decimal("0"), "C", Decimal("0"))
    assert rec.direction == Direction.LONG  # short position removed
    assert rec.executed_at == datetime(2026, 12, 18, 23, 59, 59, tzinfo=UTC)


def test_same_day_expiration_sorts_after_intraday_open() -> None:
    records, _ = _parse(
        _option("1", "SELL_TO_OPEN", "-1", "0.5", "2026-12-18T14:30:00Z"),
        _option("2", "OPTIONEXPIRATION", "1", "0", "2026-12-18T00:00:00Z"),
    )
    assert records[0].executed_at < records[1].executed_at
    assert records[1].executed_at.time().isoformat() == "23:59:59"


def test_assignment_keeps_fee_and_long_removal_direction() -> None:
    records, _ = _parse(_option("1", "OPTIONASSIGNMENT", "-1", "0", "2026-12-18T21:00:00Z", fee="5"))
    assert records[0].direction == Direction.SHORT
    assert records[0].commission == Decimal("5")
    assert records[0].executed_at == datetime(2026, 12, 18, 21, 0, tzinfo=UTC)


def test_lifecycle_without_units_is_skipped_with_warning() -> None:
    txn = _option("1", "OPTIONEXPIRATION", "0", "0", "2026-12-18")
    records, warnings = _parse(txn)
    assert records == []
    assert len(warnings) == 1


def test_dividend_skipped_silently() -> None:
    records, warnings = _parse({"transaction_id": "d", "type": "DIVIDEND", "date": "2026-12-01", "amount": "3"})
    assert (records, warnings) == ([], [])


def test_split_warns_once_per_symbol_and_date() -> None:
    split = {"transaction_id": "s", "type": "SPLIT", "date": "2026-12-01T00:00:00Z", "instrument": {"kind": "stock", "symbol": "AAPL"}}
    records, warnings = _parse(split, {**split, "transaction_id": "s2"})
    assert records == []
    assert len(warnings) == 1
    assert "corporate action" in warnings[0]


def test_unknown_type_and_unsupported_kind_warn() -> None:
    crypto = {**_stock("1", "BUY", "1", "1"), "instrument": {"kind": "crypto", "symbol": "BTC"}}
    records, warnings = _parse({"transaction_id": "x", "type": "WEIRD", "date": "2026-12-01"}, crypto)
    assert records == []
    assert any("WEIRD" in w for w in warnings)
    assert any("crypto" in w for w in warnings)


def test_null_transaction_id_is_deterministic() -> None:
    first, _ = _parse(_stock(None, "BUY", "1", "10"))
    second, _ = _parse(_stock(None, "BUY", "1", "10"))
    assert first[0].id == second[0].id
    assert first[0].id.startswith("snaptrade:f:")
    assert first[0].id.endswith(":0")


def test_identical_fills_without_id_get_distinct_ordinals() -> None:
    records, _ = _parse(_stock(None, "BUY", "1", "10"), _stock(None, "BUY", "1", "10"))
    assert records[0].id != records[1].id
    assert [r.id.rsplit(":", 1)[1] for r in records] == ["0", "1"]


def test_invalid_envelope_raises() -> None:
    with pytest.raises(ImportParseError):
        SnapTradeJSONParser().parse_raw(b'{"transactions": []}', "x.json")


def test_untimed_same_day_close_sorts_after_open_regardless_of_payload_order() -> None:
    sell = _stock("2", "SELL", "-30", "25.695", when="2026-08-04T00:00:00Z")
    buy = _stock("1", "BUY", "30", "25.6807", when="2026-08-04T00:00:00Z")
    records, _ = _parse(sell, buy)  # payload order: close first
    by_dir = {r.open_close: r for r in records}
    assert by_dir["C"].executed_at > by_dir[None].executed_at
    assert by_dir[None].executed_at == datetime(2026, 8, 4, tzinfo=UTC)


def test_timed_close_is_not_shifted() -> None:
    records, _ = _parse(_stock("2", "SELL", "-1", "10", when="2026-08-04T15:00:00Z"))
    assert records[0].executed_at == datetime(2026, 8, 4, 15, 0, tzinfo=UTC)


def test_v2_orders_enrich_untimed_same_day_round_trip() -> None:
    sell = _stock("2", "SELL", "-30", "25.695", when="2026-08-04T00:00:00Z")
    buy = _stock("1", "BUY", "30", "25.6807", when="2026-08-04T00:00:00Z")
    orders = [
        _v2_order("SELL", "WY", "30", "25.695", "2026-08-04T15:42:10Z"),
        _v2_order("BUY", "WY", "30", "25.6807", "2026-08-04T13:35:02Z"),
    ]
    for txn in (sell, buy):
        txn["instrument"] = {"kind": "stock", "symbol": "WY"}

    records, _ = _parse(sell, buy, orders=orders)
    by_id = {r.id: r for r in records}
    assert by_id["snaptrade:1"].executed_at == datetime(2026, 8, 4, 13, 35, 2, tzinfo=UTC)
    assert by_id["snaptrade:2"].executed_at == datetime(2026, 8, 4, 15, 42, 10, tzinfo=UTC)
    assert by_id["snaptrade:1"].executed_at < by_id["snaptrade:2"].executed_at


def test_orders_enrichment_handles_multiple_same_day_round_trips_1_to_1() -> None:
    b1 = _stock("b1", "BUY", "10", "100.00", when="2026-08-04")
    s1 = _stock("s1", "SELL", "-10", "101.00", when="2026-08-04")
    b2 = _stock("b2", "BUY", "10", "102.00", when="2026-08-04")
    s2 = _stock("s2", "SELL", "-10", "103.00", when="2026-08-04")
    orders = [
        _v2_order("BUY", "AAPL", "10", "102.00", "2026-08-04T16:00:00Z"),
        _v2_order("SELL", "AAPL", "10", "101.00", "2026-08-04T14:30:00Z"),
        _v2_order("BUY", "AAPL", "10", "100.00", "2026-08-04T13:30:00Z"),
        _v2_order("SELL", "AAPL", "10", "103.00", "2026-08-04T17:00:00Z"),
    ]

    records, _ = _parse(s2, b2, s1, b1, orders=orders)
    by_id = {r.id: r.executed_at for r in records}
    assert by_id["snaptrade:b1"] == datetime(2026, 8, 4, 13, 30, tzinfo=UTC)
    assert by_id["snaptrade:s1"] == datetime(2026, 8, 4, 14, 30, tzinfo=UTC)
    assert by_id["snaptrade:b2"] == datetime(2026, 8, 4, 16, 0, tzinfo=UTC)
    assert by_id["snaptrade:s2"] == datetime(2026, 8, 4, 17, 0, tzinfo=UTC)


def test_orders_enrichment_normalizes_occ_option_symbol_spacing() -> None:
    txn = _option("o1", "SELL_TO_OPEN", "-1", "2.50", "2026-12-01T00:00:00Z")
    orders = [_v2_order("SELL_TO_OPEN", "AAPL 261218P00200000", "1", "2.50", "2026-12-01T15:10:05Z")]

    records, _ = _parse(txn, orders=orders)
    assert records[0].executed_at == datetime(2026, 12, 1, 15, 10, 5, tzinfo=UTC)


def test_orders_enrichment_matches_us_extended_hours_eastern_date() -> None:
    txn = _stock("eh1", "BUY", "5", "150.00", when="2026-08-04T00:00:00Z")
    # 2026-08-05T00:05:00Z == 2026-08-04T20:05:00-04:00 (EDT)
    orders = [_v2_order("BUY", "AAPL", "5", "150.00", "2026-08-05T00:05:00Z")]

    records, _ = _parse(txn, orders=orders)
    assert records[0].executed_at == datetime(2026, 8, 5, 0, 5, tzinfo=UTC)


def test_orders_enrichment_penny_tolerance_and_price_mismatch_fallback() -> None:
    close_match = _stock("m1", "SELL", "-30", "25.6807", when="2026-08-04T00:00:00Z")
    mismatch = _stock("m2", "SELL", "-30", "25.6800", when="2026-08-04T00:00:00Z")
    orders = [
        _v2_order("SELL", "AAPL", "30", "25.68", "2026-08-04T14:00:00Z"),
        _v2_order("SELL", "AAPL", "30", "26.50", "2026-08-04T18:00:00Z"),
    ]

    records, _ = _parse(close_match, mismatch, orders=orders)
    by_id = {r.id: r.executed_at for r in records}
    assert by_id["snaptrade:m1"] == datetime(2026, 8, 4, 14, 0, tzinfo=UTC)
    assert by_id["snaptrade:m2"] == datetime(2026, 8, 4, 0, 0, 1, tzinfo=UTC)


def test_orders_enrichment_ignores_unfilled_and_missing_time_executed() -> None:
    txn = _stock("c1", "SELL", "-10", "100", when="2026-08-04T00:00:00Z")
    orders = [
        _v2_order("SELL", "AAPL", "10", "100", "2026-08-04T14:00:00Z", status="CANCELED"),
        _v2_order("SELL", "AAPL", "10", "100", "2026-08-04T14:05:00Z", status="PENDING"),
        _v2_order("SELL", "AAPL", "10", "100", None, status="EXECUTED", time_placed="2026-08-04T14:10:00Z"),
    ]

    records, _ = _parse(txn, orders=orders)
    assert records[0].executed_at == datetime(2026, 8, 4, 0, 0, 1, tzinfo=UTC)


def test_timed_transaction_not_overwritten_and_does_not_consume_order() -> None:
    timed = _stock("t1", "BUY", "10", "100", when="2026-08-04T13:00:00Z")
    untimed = _stock("t2", "BUY", "10", "100", when="2026-08-04T00:00:00Z")
    orders = [_v2_order("BUY", "AAPL", "10", "100", "2026-08-04T15:30:00Z")]

    records, _ = _parse(timed, untimed, orders=orders)
    assert records[0].executed_at == datetime(2026, 8, 4, 13, 0, tzinfo=UTC)
    assert records[1].executed_at == datetime(2026, 8, 4, 15, 30, tzinfo=UTC)


def test_v1_flat_order_format_fallback() -> None:
    txn = _stock("v1", "BUY", "10", "100", when="2026-08-04")
    v1_orders = [
        {
            "status": "EXECUTED",
            "action": "BUY",
            "filled_quantity": "10",
            "execution_price": "100",
            "time_executed": "2026-08-04T14:22:33Z",
            "universal_symbol": {"symbol": "AAPL"},
        }
    ]

    records, _ = _parse(txn, orders=v1_orders)
    assert records[0].executed_at == datetime(2026, 8, 4, 14, 22, 33, tzinfo=UTC)


def test_fingerprint_is_stable_with_and_without_orders_enrichment() -> None:
    txn = _stock(None, "BUY", "10", "100", when="2026-08-04T00:00:00Z")
    orders = [_v2_order("BUY", "AAPL", "10", "100", "2026-08-04T14:00:00Z")]

    without_orders, _ = _parse(txn)
    with_orders, _ = _parse(txn, orders=orders)
    assert without_orders[0].id == with_orders[0].id
    assert with_orders[0].executed_at == datetime(2026, 8, 4, 14, 0, tzinfo=UTC)


def test_invalid_orders_envelope_raises() -> None:
    raw = json.dumps({"format": "snaptrade.transactions", "snaptrade_account_id": "acc-1", "transactions": [], "orders": "bad"}).encode()
    with pytest.raises(ImportParseError):
        SnapTradeJSONParser().parse_raw(raw, "x.json")
