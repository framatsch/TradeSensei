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

"""Exhaustive harness for spreads that are closed in several orders.

An independent reference model matches every closing unit to the oldest open
unit. ``build_combo_positions`` must agree with it for every way to open and
close up to four spreads.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.models.trade import AssetClass, Direction
from app.schemas.trade import TradeCreate
from app.utils.parsers.aggregator import TradeCreateWithSources, build_combo_positions

_START = datetime(2026, 7, 1, 15, 0, tzinfo=UTC)
_MAX_UNITS = 4


@dataclass
class ExpectedSpread:
    """Reference result for one opening order; ``closes`` maps close index to units."""

    size: int
    closes: dict[int, int] = field(default_factory=dict)

    @property
    def closed_units(self) -> int:
        return sum(self.closes.values())

    @property
    def is_closed(self) -> bool:
        return self.closed_units == self.size


def match_oldest_first(opens: Sequence[int], closes: Sequence[int]) -> list[ExpectedSpread]:
    """Match closing units one by one to the oldest open unit."""
    spreads = [ExpectedSpread(size) for size in opens]
    for index, units in enumerate(closes):
        for _ in range(units):
            spread = next(s for s in spreads if not s.is_closed)
            spread.closes[index] = spread.closes.get(index, 0) + 1
    return spreads


def unit_pnls(close_index: int) -> tuple[Decimal, Decimal]:
    """Return the P&L per spread of the short and the long leg, different for every close."""
    return Decimal(300 + 10 * close_index), Decimal(-200 - close_index)


def _compositions(total: int) -> Iterator[tuple[int, ...]]:
    if total == 0:
        yield ()
    for first in range(1, total + 1):
        for rest in _compositions(total - first):
            yield (first, *rest)


def _leg(order: str, conid: str, units: int, when: datetime, *, opening: bool, pnl: Decimal | None = None, fill: int = 0) -> TradeCreate:
    is_short_leg = conid == "short"
    return TradeCreate(
        symbol="SPY",
        direction=Direction.SHORT if is_short_leg is opening else Direction.LONG,
        asset_class=AssetClass.OPTION,
        quantity=Decimal(units),
        entry_price=Decimal("5"),
        commission=Decimal(units),
        opened_at=when,
        broker_conid=conid,
        source_execution_id=f"{order}-{conid}-{fill}",
        broker_order_id=order,
        open_close="O" if opening else "C",
        net_cash=Decimal(500 if is_short_leg else -300) * units * (1 if opening else -1),
        pnl=pnl,
    )


def _executions(opens: Sequence[int], closes: Sequence[int], *, single_fills: bool) -> list[TradeCreate]:
    rows: list[TradeCreate] = []
    for index, units in enumerate(opens):
        for conid in ("short", "long"):
            rows.append(_leg(f"open{index}", conid, units, _START + timedelta(days=index), opening=True))
    for index, units in enumerate(closes):
        when = _START + timedelta(days=20 + index)
        for conid, pnl in zip(("short", "long"), unit_pnls(index), strict=True):
            fills = [1] * units if single_fills else [units]
            for number, size in enumerate(fills):
                rows.append(_leg(f"close{index}", conid, size, when, opening=False, pnl=pnl * size, fill=number))
    return rows


def _assert_matches(result: TradeCreateWithSources, expected: ExpectedSpread, order: int) -> None:
    trade = result.trade_create
    assert trade.broker_order_id == f"open{order}"
    opening = sum(a.quantity_used for a in result.source_executions if str(a.execution_id).startswith("open"))
    closing = sum(a.quantity_used for a in result.source_executions if str(a.execution_id).startswith("close"))
    assert opening == 2 * expected.size
    assert round(closing, 10) == 2 * expected.closed_units
    # Every fill carries a commission of one per contract.
    assert trade.commission is not None
    assert round(trade.commission, 10) == 2 * expected.size + 2 * expected.closed_units
    if not expected.is_closed:
        assert (trade.closed_at, trade.pnl, trade.net_pnl) == (None, None, None)
        return
    assert trade.closed_at == _START + timedelta(days=20 + max(expected.closes))
    pnl = sum(sum(unit_pnls(index)) * units for index, units in expected.closes.items())
    assert trade.pnl is not None
    assert trade.net_pnl is not None
    assert round(trade.pnl, 10) == pnl
    assert round(trade.net_pnl, 10) == pnl - 4 * expected.size


_CASES = [
    (opens, closes) for total in range(1, _MAX_UNITS + 1) for opens in _compositions(total) for closed in range(total + 1) for closes in _compositions(closed)
]


@pytest.mark.unit
@pytest.mark.parametrize("single_fills", [False, True], ids=["one_fill", "single_fills"])
@pytest.mark.parametrize(("opens", "closes"), _CASES, ids=lambda sizes: "-".join(map(str, sizes)) or "none")
def test_build_combo_positions_every_partial_close_matches_reference(opens: tuple[int, ...], closes: tuple[int, ...], single_fills: bool) -> None:
    result = build_combo_positions(_executions(opens, closes, single_fills=single_fills))

    assert result.warnings == []
    assert result.fifo_executions == []
    assert len(result.combo_trades) == len(opens)
    for order, (trade, expected) in enumerate(zip(result.combo_trades, match_oldest_first(opens, closes), strict=True)):
        _assert_matches(trade, expected, order)


@pytest.mark.unit
def test_build_combo_positions_close_larger_than_open_rest_warns() -> None:
    """A close for more than the open rest closes the spread and reports the excess."""
    result = build_combo_positions(_executions((2,), (1, 2), single_fills=False))

    assert len(result.warnings) == 1
    assert "close1" in result.warnings[0]
    assert result.combo_trades[0].trade_create.closed_at is not None


@pytest.mark.unit
def test_build_combo_positions_other_contracts_do_not_touch_partly_closed_spread() -> None:
    rows = _executions((2,), (1,), single_fills=False)
    when = _START + timedelta(days=30)
    foreign = [
        _leg("foreign", conid, 1, when, opening=False, pnl=Decimal("7")).model_copy(update={"broker_conid": f"other-{conid}"}) for conid in ("short", "long")
    ]

    result = build_combo_positions([*rows, *foreign])

    assert len(result.warnings) == 1
    assert "foreign" in result.warnings[0]
    _assert_matches(result.combo_trades[0], match_oldest_first((2,), (1,))[0], 0)


@pytest.mark.unit
def test_build_combo_positions_ratio_spread_still_closes_as_whole() -> None:
    def scaled(rows: list[TradeCreate]) -> list[TradeCreate]:
        return [row.model_copy(update={"quantity": row.quantity * 2}) if row.broker_conid == "long" and row.quantity else row for row in rows]

    result = build_combo_positions(scaled(_executions((1,), (1,), single_fills=False)))

    assert result.warnings == []
    assert result.combo_trades[0].trade_create.closed_at is not None
    assert result.combo_trades[0].trade_create.pnl == sum(unit_pnls(0))


@pytest.mark.unit
def test_build_combo_positions_ratio_spread_present_does_not_reuse_partly_closed_spread() -> None:
    """The whole-order fallback must not close more units than are still open."""
    rows = _executions((2,), (1, 2), single_fills=False)
    between_closes = _START + timedelta(days=20, hours=12)
    ratio = [
        _leg("ratio", "short", 1, between_closes, opening=True),
        _leg("ratio", "long", 2, between_closes, opening=True),
    ]

    result = build_combo_positions([*rows, *ratio])

    closing = sum(allocation.quantity_used for allocation in result.combo_trades[0].source_executions if str(allocation.execution_id).startswith("close"))
    assert closing <= 4


@pytest.mark.unit
def test_build_combo_positions_mixed_order_of_open_trade_is_still_reported() -> None:
    """Reserved closing legs must not turn a mixed order into a plain opening order."""
    trade_id = uuid.uuid4()
    rows = [
        _leg("mixed", conid, units, _START, opening=opening, pnl=None if opening else Decimal(1)).model_copy(update={"source_execution_id": uuid.uuid4()})
        for conid in ("short", "long")
        for opening, units in ((True, 2), (False, 1))
    ]
    fixed = {row.source_execution_id: trade_id for row in rows if isinstance(row.source_execution_id, uuid.UUID)}

    result = build_combo_positions(rows, fixed_trade_by_execution_id=fixed)

    assert result.combo_trades == []
    assert len(result.warnings) == 1
    assert "mixed" in result.warnings[0]
