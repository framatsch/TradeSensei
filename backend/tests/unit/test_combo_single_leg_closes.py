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

"""Unit tests for spreads whose legs are closed one by one (combo-positions spec)."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.models.trade import AssetClass, Direction
from app.schemas.trade import TradeCreate
from app.utils.parsers.aggregator import (
    ComboBuildResult,
    TradeCreateWithSources,
    aggregate_executions_fifo_with_sources,
    build_combo_positions,
)

pytestmark = pytest.mark.unit

_START = datetime(2026, 12, 1, 15, tzinfo=UTC)


def _at(day: float) -> datetime:
    return _START + timedelta(days=day)


def _row(name: str, conid: str, quantity: str, price: str, day: float, **changes: Any) -> TradeCreate:
    """Return one execution. A negative quantity sells; a missing order id gives a single-leg order."""
    amount = Decimal(quantity)
    marker = changes.pop("open_close", "O")
    values: dict[str, Any] = {
        "symbol": "TLT",
        "direction": Direction.LONG if amount > 0 else Direction.SHORT,
        "asset_class": AssetClass.OPTION,
        "quantity": abs(amount),
        "entry_price": Decimal(price),
        "multiplier": 100,
        "opened_at": _at(day),
        "broker_conid": conid,
        "source_execution_id": name,
        "broker_order_id": f"single-{name}",
        "open_close": marker,
        "net_cash": -amount * Decimal(price) * 100,
        "pnl": Decimal(0) if marker == "C" else None,
    }
    return TradeCreate(**{**values, **changes})


def _close(name: str, conid: str, quantity: str, price: str, day: float, **changes: Any) -> TradeCreate:
    return _row(name, conid, quantity, price, day, open_close="C", **changes)


def _spread(
    order: str,
    day: float,
    short: tuple[str, str],
    long: tuple[str, str],
    units: int = 1,
    long_units: int | None = None,
) -> list[TradeCreate]:
    return [
        _row(f"{order}-short", short[0], str(-units), short[1], day, broker_order_id=order),
        _row(f"{order}-long", long[0], str(long_units or units), long[1], day, broker_order_id=order),
    ]


def _combo_close(order: str, day: float, short: tuple[str, str], long: tuple[str, str], units: int = 1) -> list[TradeCreate]:
    return [
        _close(f"{order}-short", short[0], str(units), short[1], day, broker_order_id=order),
        _close(f"{order}-long", long[0], str(-units), long[1], day, broker_order_id=order),
    ]


class Outcome:
    """Combos by opening order and single trades, as the import would create them."""

    def __init__(self, rows: list[TradeCreate], **options: Any) -> None:
        self.combo_result: ComboBuildResult = build_combo_positions(rows, **options)
        self.combos: dict[str | None, TradeCreateWithSources] = {item.trade_create.broker_order_id: item for item in self.combo_result.combo_trades}
        self.singles = aggregate_executions_fifo_with_sources(self.combo_result.fifo_executions, protected_contracts=options.get("suppressed_contracts"))

    def sources(self, order: str) -> dict[str, Decimal]:
        return {str(item.execution_id): item.quantity_used for item in self.combos[order].source_executions}

    def trade(self, order: str) -> TradeCreate:
        return self.combos[order].trade_create

    @property
    def false_trades(self) -> list[tuple[str, Decimal | None]]:
        return [
            (str(item.trade_create.source_execution_id), item.trade_create.quantity)
            for item in self.singles
            if item.trade_create.entry_price == Decimal("0.001")
        ]


TLT = _spread("open", 0, ("80", "0.40"), ("75", "0.13"))


def test_both_legs_closed_with_separate_orders() -> None:
    result = Outcome([*TLT, _close("buy", "80", "1", "0.81", 7), _close("sell", "75", "-1", "0.02", 7.1)])

    trade = result.trade("open")
    assert (trade.closed_at, trade.pnl, trade.net_pnl) == (_at(7.1), Decimal(-52), Decimal(-52))
    assert result.sources("open").keys() == {"open-short", "open-long", "buy", "sell"}
    assert (result.singles, result.combo_result.warnings) == ([], [])


def test_only_the_short_leg_is_bought_back() -> None:
    result = Outcome([*TLT, _close("buy", "80", "1", "0.81", 7, commission=Decimal(1))])

    trade = result.trade("open")
    assert (trade.closed_at, trade.pnl, trade.net_pnl, trade.commission) == (None, None, None, 1)
    assert "buy" in result.sources("open")
    assert result.singles == []


def _two_spreads_sharing_a_contract() -> list[TradeCreate]:
    return [*_spread("one", 1, ("100", "1.00"), ("95", "0.40")), *_spread("two", 2, ("100", "1.00"), ("90", "0.30"))]


def test_two_spreads_share_a_contract() -> None:
    result = Outcome(
        [
            *_two_spreads_sharing_a_contract(),
            _close("buy", "100", "2", "0.50", 3, commission=Decimal(3), pnl=Decimal(90)),
            _close("sell95", "95", "-1", "0.10", 4),
            _close("sell90", "90", "-1", "0.05", 5),
        ]
    )

    assert (result.trade("one").pnl, result.trade("two").pnl) == (20, 25)
    assert (result.sources("one")["buy"], result.sources("two")["buy"]) == (1, 1)
    assert (result.trade("one").commission, result.trade("two").commission) == (Decimal("1.5"), Decimal("1.5"))
    assert result.singles == []


def test_only_one_of_two_spreads_sharing_a_contract_is_closed() -> None:
    result = Outcome([*_two_spreads_sharing_a_contract(), _close("buy", "100", "1", "0.50", 3)])

    assert "buy" in result.sources("one")
    assert "buy" not in result.sources("two")
    assert (result.trade("one").closed_at, result.trade("two").closed_at) == (None, None)


def test_combo_order_after_a_single_leg_close() -> None:
    legs = ("80", "0.40"), ("75", "0.13")
    result = Outcome(
        [
            *_spread("old", 0, *legs),
            *_spread("young", 1, *legs),
            _close("buy", "80", "1", "0.81", 2),
            *_combo_close("close", 3, ("80", "0.5"), ("75", "0.1")),
        ]
    )

    assert result.trade("young").closed_at == _at(3)
    assert result.trade("old").closed_at is None
    assert result.sources("old").keys() == {"old-short", "old-long", "buy"}


def test_stray_single_leg_close_before_the_whole_combo_close() -> None:
    result = Outcome(
        [
            *_spread("open", 0, ("54", "0.65"), ("48", "0.11")),
            _close("stray", "54", "1", "0.30", 1),
            *_combo_close("close", 2, ("54", "0.10"), ("48", "0.02")),
        ]
    )

    assert result.trade("open").closed_at == _at(2)
    assert result.trade("open").pnl == 46
    assert len(result.sources("open")) == 4
    assert result.false_trades == [("stray", 1)]
    assert result.combo_result.warnings == []


def test_released_close_belongs_to_another_spread() -> None:
    result = Outcome(
        [
            *_spread("one", 1, ("54", "0.65"), ("48.5", "0.11")),
            *_spread("two", 2, ("54", "0.65"), ("45", "0.05")),
            _close("buy", "54", "1", "0.30", 3),
            *_combo_close("close", 4, ("54", "0.10"), ("48.5", "0.02")),
        ]
    )

    assert result.sources("one").keys() == {"one-short", "one-long", "close-short", "close-long"}
    assert result.sources("two").keys() == {"two-short", "two-long", "buy"}
    assert result.trade("two").closed_at is None
    assert result.singles == []


def test_only_the_blocking_close_is_released() -> None:
    result = Outcome(
        [
            *_spread("open", 0, ("80", "0.40"), ("75", "0.13"), units=3),
            _close("first", "80", "1", "0.30", 1),
            _close("second", "80", "1", "0.30", 2),
            *_combo_close("close", 3, ("80", "0.10"), ("75", "0.02"), units=2),
        ]
    )

    assert result.false_trades == [("second", 1)]
    assert "first" in result.sources("open")
    assert result.trade("open").closed_at is None


@pytest.mark.parametrize(("bought", "sold"), [(1, 1), (2, 1), (1, 2)])
def test_whole_combo_close_after_stray_closes_of_both_legs(bought: int, sold: int) -> None:
    """The combo order closes both units, although the stray closes leave less than that open."""
    result = Outcome(
        [
            *_spread("open", 0, ("54", "1.00"), ("48", "0.40"), units=2),
            *[_close(f"buy{number}", "54", "1", "0.50", 1 + number / 10) for number in range(bought)],
            *[_close(f"sell{number}", "48", "-1", "0.10", 2 + number / 10) for number in range(sold)],
            *_combo_close("close", 3, ("54", "0.20"), ("48", "0.05"), units=2),
        ]
    )

    assert result.combo_result.warnings == []
    assert result.sources("open") == {"open-short": 2, "open-long": 2, "close-short": 2, "close-long": 2}
    # (1.00 - 0.20) * 200 + (0.05 - 0.40) * 200
    assert (result.trade("open").closed_at, result.trade("open").pnl) == (_at(3), 90)
    assert len(result.false_trades) == bought + sold


@pytest.mark.parametrize("closed_by", ["combo_order", "single_orders"])
def test_closed_ratio_spread_does_not_disturb_a_later_spread(closed_by: str) -> None:
    rows = [
        *_spread("ratio", 0, ("54", "1.00"), ("48", "0.40"), units=1, long_units=2),
        _close("ratio-buy", "54", "1", "0.50", 1, **({"broker_order_id": "ratio-close"} if closed_by == "combo_order" else {})),
        _close("ratio-sell", "48", "-2", "0.10", 1, **({"broker_order_id": "ratio-close"} if closed_by == "combo_order" else {})),
        *_spread("open", 2, ("54", "1.00"), ("48", "0.40"), units=2),
        *_combo_close("close1", 3, ("54", "0.20"), ("48", "0.05")),
        *_combo_close("close2", 4, ("54", "0.20"), ("48", "0.05")),
    ]

    partly, complete = Outcome(rows[:-2]), Outcome(rows)

    assert partly.combo_result.warnings == complete.combo_result.warnings == []
    assert (partly.trade("open").closed_at, len(partly.sources("open"))) == (None, 4)
    assert (complete.trade("open").closed_at, complete.trade("open").pnl) == (_at(4), 90)
    assert complete.trade("ratio").closed_at == _at(1)


def test_same_spread_opened_again_after_it_was_closed_leg_by_leg() -> None:
    legs = ("80", "0.40"), ("75", "0.13")
    result = Outcome(
        [
            *_spread("first", 1, *legs),
            _close("buy", "80", "1", "0.81", 3),
            _close("sell", "75", "-1", "0.02", 4),
            *_spread("second", 5, *legs),
            *_combo_close("close", 6, ("80", "0.5"), ("75", "0.1")),
        ]
    )

    assert result.sources("first").keys() == {"first-short", "first-long", "buy", "sell"}
    assert result.sources("second").keys() == {"second-short", "second-long", "close-short", "close-long"}
    assert (result.trade("first").closed_at, result.trade("second").closed_at) == (_at(4), _at(6))


def test_single_position_on_the_same_contract_is_closed_first() -> None:
    result = Outcome([*TLT, _row("single", "80", "-1", "0.90", 1), _close("buy", "80", "1", "0.50", 2)])

    (single,) = result.singles
    assert (single.trade_create.pnl, single.trade_create.closed_at) == (40, _at(2))
    assert "buy" not in result.sources("open")


def test_contract_is_reopened_later() -> None:
    result = Outcome(
        [
            *TLT,
            _close("buy", "80", "1", "0.81", 1),
            _close("sell", "75", "-1", "0.02", 1),
            _row("again", "80", "-1", "0.60", 2),
            _close("end", "80", "1", "0.20", 3),
        ]
    )

    (single,) = result.singles
    assert (single.trade_create.pnl, single.trade_create.source_execution_id) == (40, "again")
    assert result.trade("open").pnl == -52


def test_ratio_spread_closed_in_parts() -> None:
    rows = [
        *_spread("open", 0, ("500", "5"), ("495", "2"), long_units=2),
        _close("buy", "500", "1", "6", 1),
        _close("sell1", "495", "-1", "3", 2),
        _close("sell2", "495", "-1", "1", 3),
    ]

    assert Outcome(rows[:-1]).trade("open").closed_at is None
    result = Outcome(rows)
    assert (result.trade("open").closed_at, result.trade("open").pnl) == (_at(3), -100)
    assert result.singles == []


def test_ratio_spread_whole_order_wins_over_a_stray_close() -> None:
    close = [
        _close("close-short", "500", "1", "6", 2, broker_order_id="close"),
        _close("close-long", "495", "-2", "3", 2, broker_order_id="close"),
    ]
    result = Outcome([*_spread("open", 0, ("500", "5"), ("495", "2"), long_units=2), _close("stray", "495", "-1", "3", 1), *close])

    assert result.trade("open").closed_at == _at(2)
    assert result.false_trades == [("stray", 1)]


def test_more_contracts_closed_than_open() -> None:
    row = _close("buy", "80", "3", "0.81", 1, commission=Decimal(3), pnl=Decimal(-90))
    before = row.model_copy(deep=True)
    result = Outcome([*TLT, row])

    assert result.sources("open")["buy"] == 1
    assert result.trade("open").commission == 1
    assert result.false_trades == [("buy", 2)]
    (rest,) = result.combo_result.fifo_executions
    assert (rest.quantity, rest.commission, rest.pnl) == (2, 2, -60)
    assert row == before


def test_flip_of_a_single_position_offers_only_the_rest() -> None:
    result = Outcome([*TLT, _row("single", "80", "-1", "0.90", 1), _close("buy", "80", "2", "0.50", 2)])

    assert result.sources("open")["buy"] == 1
    (single,) = result.singles
    assert (single.trade_create.quantity, single.trade_create.pnl) == (1, 40)


def test_expiry_rows_without_order_id_close_the_spread() -> None:
    result = Outcome(
        [
            *_spread("open", 0, ("40", "0.30"), ("36", "0.07")),
            _close("e1", "40", "1", "0", 30, broker_order_id=None),
            _close("e2", "36", "-1", "0", 30, broker_order_id=None),
        ]
    )
    assert (result.trade("open").pnl, result.singles) == (23, [])


def test_close_in_the_second_of_the_opening_follows_the_opening() -> None:
    result = Outcome([_close("buy", "80", "1", "0.81", 0), *TLT])
    assert "buy" in result.sources("open")


@pytest.mark.parametrize(
    "row",
    [
        _close("other", "80", "1", "0.81", -1),
        _close("other", "80", "-1", "0.81", 1),
        _close("other", "80", "1", "0.81", 1, symbol="XLE"),
        _close("other", "81", "1", "0.81", 1),
        _close("other", "80", "1", "0.81", 1, is_mixed_execution=True),
    ],
    ids=["before-opening", "same-direction", "other-symbol", "other-contract", "mixed"],
)
def test_close_that_does_not_belong_to_the_spread(row: TradeCreate) -> None:
    result = Outcome([*TLT, row])
    assert result.sources("open").keys() == {"open-short", "open-long"}
    assert result.false_trades == [("other", 1)]


def test_thirds_of_a_divided_execution_close_the_leg() -> None:
    thirds = [_close(f"t{number}", "80", "0.33333333", "0.81", 1) for number in range(3)]
    result = Outcome([*TLT, *thirds, _close("sell", "75", "-1", "0.02", 2)])
    assert result.trade("open").closed_at == _at(2)
    assert result.trade("open").pnl == -52


def test_suppressed_contract_is_linked_only_completely() -> None:
    suppressed: dict[str, Any] = {"suppressed_contracts": {("TLT", "75")}}

    partly = Outcome([*TLT, _close("expiry", "75", "-2", "0", 1)], **suppressed)
    assert "expiry" not in partly.sources("open")
    assert partly.singles == []

    whole = Outcome([*TLT, _close("expiry", "75", "-1", "0", 1)], **suppressed)
    assert "expiry" in whole.sources("open")


def test_release_does_not_leave_a_partial_link_on_a_suppressed_contract() -> None:
    result = Outcome(
        [
            *_spread("one", 1, ("500", "1"), ("495", "0.5")),
            *_spread("two", 2, ("510", "1"), ("495", "0.5")),
            _close("expiry", "495", "-2", "0", 3),
            *_combo_close("close", 4, ("500", "0.1"), ("495", "0.1")),
        ],
        suppressed_contracts={("TLT", "495")},
    )

    assert result.trade("one").closed_at == _at(4)
    assert result.sources("two").keys() == {"two-short", "two-long"}


def test_no_message_is_logged_twice(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        build_combo_positions([*TLT, _close("expiry", "75", "-2", "0", 1)], suppressed_contracts={("TLT", "75")})
    assert caplog.records == []


@pytest.mark.parametrize("conid", ["80", None], ids=["conid", "terms-only"])
@pytest.mark.parametrize("marker", ["C", None])
def test_close_held_by_an_open_documented_spread_stays_with_it(conid: str | None, marker: str | None) -> None:
    trade_id, other_id, held_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    legs = ("80", "0.40"), ("75", "0.13")
    old, young = _spread("old", 0, *legs), _spread("young", 1, *legs)
    owner: dict[uuid.UUID, uuid.UUID] = {held_id: trade_id}
    for rows, owner_id in ((old, other_id), (young, trade_id)):
        for row in rows:
            row.source_execution_id = uuid.uuid4()
            owner[row.source_execution_id] = owner_id
    held = _close("x", "80", "1", "0.81", 2, source_execution_id=held_id, broker_conid=conid, pnl=None)
    held.open_close = marker

    result = Outcome([*old, *young, held], fixed_trade_by_execution_id=owner, contract_by_execution_id={held_id: "80"})

    assert str(held_id) in result.sources("young")
    assert str(held_id) not in result.sources("old")
    assert result.singles == []
