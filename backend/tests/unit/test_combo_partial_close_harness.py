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
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import permutations, product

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


def _close_prices(close_index: int) -> tuple[Decimal, Decimal]:
    """Return the closing prices that give :func:`unit_pnls` for legs opened at 5."""
    short_pnl, long_pnl = unit_pnls(close_index)
    return Decimal(5) - short_pnl / 100, Decimal(5) + long_pnl / 100


def _compositions(total: int) -> Iterator[tuple[int, ...]]:
    if total == 0:
        yield ()
    for first in range(1, total + 1):
        for rest in _compositions(total - first):
            yield (first, *rest)


def _leg(order: str, conid: str, units: int, when: datetime, *, opening: bool, price: Decimal = Decimal(5), fill: int = 0) -> TradeCreate:
    is_short_leg = conid == "short"
    return TradeCreate(
        symbol="SPY",
        direction=Direction.SHORT if is_short_leg is opening else Direction.LONG,
        asset_class=AssetClass.OPTION,
        quantity=Decimal(units),
        entry_price=price,
        multiplier=100,
        commission=Decimal(units),
        opened_at=when,
        broker_conid=conid,
        source_execution_id=f"{order}-{conid}-{fill}",
        broker_order_id=order,
        open_close="O" if opening else "C",
        net_cash=Decimal(500 if is_short_leg else -300) * units * (1 if opening else -1),
        # The broker value contradicts the prices, so a test fails when it is used.
        pnl=None if opening else Decimal(-1),
    )


def _executions(opens: Sequence[int], closes: Sequence[int], *, single_fills: bool) -> list[TradeCreate]:
    rows: list[TradeCreate] = []
    for index, units in enumerate(opens):
        for conid in ("short", "long"):
            rows.append(_leg(f"open{index}", conid, units, _START + timedelta(days=index), opening=True))
    for index, units in enumerate(closes):
        when = _START + timedelta(days=20 + index)
        for conid, price in zip(("short", "long"), _close_prices(index), strict=True):
            fills = [1] * units if single_fills else [units]
            for number, size in enumerate(fills):
                rows.append(_leg(f"close{index}", conid, size, when, opening=False, price=price, fill=number))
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
    foreign = [_leg("foreign", conid, 1, when, opening=False).model_copy(update={"broker_conid": f"other-{conid}"}) for conid in ("short", "long")]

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
    assert result.combo_trades[0].trade_create.pnl == unit_pnls(0)[0] + 2 * unit_pnls(0)[1]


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
        _leg("mixed", conid, units, _START, opening=opening).model_copy(update={"source_execution_id": uuid.uuid4()})
        for conid in ("short", "long")
        for opening, units in ((True, 2), (False, 1))
    ]
    fixed = {row.source_execution_id: trade_id for row in rows if isinstance(row.source_execution_id, uuid.UUID)}

    result = build_combo_positions(rows, fixed_trade_by_execution_id=fixed)

    assert result.combo_trades == []
    assert len(result.warnings) == 1
    assert "mixed" in result.warnings[0]


# ── Legs closed one by one ───────────────────────────────────────────────────

# Contracts of each spread: the short leg first.
_LEG_CASES = [(("a", "b"),), (("a", "b"), ("a", "c")), (("a", "b"), ("a", "b")), (("a", "b"), ("c", "b")), (("a", "b"), ("a", "c"), ("a", "b"))]


def _contract_leg(name: str, order: str, contract: str, day: int, *, buys: bool, opening: bool, price: int, units: int = 1) -> TradeCreate:
    return TradeCreate(
        symbol="SPY",
        direction=Direction.LONG if buys else Direction.SHORT,
        asset_class=AssetClass.OPTION,
        quantity=Decimal(units),
        entry_price=Decimal(price),
        commission=Decimal(units),
        opened_at=_START + timedelta(days=day),
        broker_conid=contract,
        source_execution_id=name,
        broker_order_id=order,
        open_close="O" if opening else "C",
        net_cash=Decimal(price * units * (-1 if buys else 1)),
        pnl=None if opening else Decimal(-1),
    )


def _open_spreads(spreads: Sequence[tuple[str, str]]) -> list[TradeCreate]:
    return [
        _contract_leg(f"open{index}-{contract}", f"open{index}", contract, index, buys=position == 1, opening=True, price=100 + index)
        for index, contracts in enumerate(spreads)
        for position, contract in enumerate(contracts)
    ]


@pytest.mark.unit
@pytest.mark.parametrize("spreads", _LEG_CASES, ids=lambda spreads: "-".join("".join(contracts) for contracts in spreads))
def test_every_order_of_single_leg_closes_matches_reference(spreads: tuple[tuple[str, str], ...]) -> None:
    """Each close goes to the oldest spread that still holds the contract, whatever the order of the closes."""
    legs = [(contract, position == 1) for contracts in spreads for position, contract in enumerate(contracts)]
    for length in range(len(legs) + 1):
        for order in set(permutations(legs, length)):
            rows = _open_spreads(spreads)
            expected: list[dict[str, int]] = [{} for _ in spreads]
            for index, (contract, was_bought) in enumerate(order):
                rows.append(_contract_leg(f"close{index}", f"close{index}", contract, 20 + index, buys=not was_bought, opening=False, price=10 + index))
                target = next(number for number, contracts in enumerate(spreads) if contract in contracts and contract not in expected[number])
                expected[target][contract] = index

            result = build_combo_positions(rows)

            assert (result.fifo_executions, result.warnings) == ([], [])
            for number, (contracts, closes) in enumerate(zip(spreads, expected, strict=True)):
                item = result.combo_trades[number]
                assert {str(a.execution_id) for a in item.source_executions if str(a.execution_id).startswith("close")} == {
                    f"close{index}" for index in closes.values()
                }
                if len(closes) < 2:
                    assert (item.trade_create.closed_at, item.trade_create.pnl) == (None, None)
                    continue
                assert item.trade_create.closed_at == _START + timedelta(days=20 + max(closes.values()))
                short, long = contracts
                assert item.trade_create.pnl == (100 + number - 10 - closes[short]) + (10 + closes[long] - 100 - number)
                assert item.trade_create.net_pnl == item.trade_create.pnl - 4


@pytest.mark.unit
@pytest.mark.parametrize("spreads", _LEG_CASES[1:], ids=lambda spreads: "-".join("".join(contracts) for contracts in spreads))
def test_mixed_closes_lose_and_invent_nothing(spreads: tuple[tuple[str, str], ...]) -> None:
    """Combo orders, single closes and too large closes in every order: quantity and commission add up, and nothing is overclosed."""
    kinds: list[tuple[str, tuple[str, ...], int]] = [("combo", contracts, 1) for contracts in dict.fromkeys(spreads)]
    kinds += [("single", (contract,), units) for contract in sorted({c for contracts in spreads for c in contracts}) for units in (1, 2)]
    bought = {contracts[1] for contracts in spreads}
    for sequence in product(kinds, repeat=4):
        rows = _open_spreads(spreads)
        for index, (_kind, contracts, units) in enumerate(sequence):
            rows += [
                _contract_leg(f"close{index}-{c}", f"close{index}", c, 20 + index, buys=c not in bought, opening=False, price=10, units=units)
                for c in contracts
            ]

        result = build_combo_positions(rows)

        used: Counter[str] = Counter()
        for item, contracts in zip(result.combo_trades, spreads, strict=True):
            per_contract: Counter[str] = Counter()
            for allocation in item.source_executions:
                name = str(allocation.execution_id)
                used[name] += int(allocation.quantity_used)
                if name.startswith("close"):
                    per_contract[name.split("-")[1]] += int(allocation.quantity_used)
            anomalous = item.trade_create.closed_at is None and per_contract.keys() - set(contracts)
            if not anomalous and not result.warnings:
                assert max(per_contract.values(), default=0) <= 1
                assert (item.trade_create.closed_at is not None) == (sum(per_contract.values()) == 2)
        for row in result.fifo_executions:
            used[str(row.source_execution_id)] += int(row.quantity or 0)
        unmatched_orders = {warning.split()[4].rstrip(":") for warning in result.warnings}
        for row in rows:
            name = str(row.source_execution_id)
            if row.broker_order_id in unmatched_orders:
                assert used[name] <= int(row.quantity or 0)
            else:
                assert used[name] == row.quantity


@pytest.mark.unit
@pytest.mark.parametrize("opens", [(2,), (1, 2), (2, 1)])
def test_mixed_closes_of_several_units_never_overclose(opens: tuple[int, ...]) -> None:
    """A combo order is reported only when more units are closed than single-leg closes could make room for."""
    kinds = [(("a", "b"), 1), (("a", "b"), 2), (("a",), 1), (("a",), 2), (("b",), 1), (("b",), 2)]
    for sequence in product(kinds, repeat=4):
        rows = [
            _contract_leg(f"open{index}-{c}", f"open{index}", c, index, buys=c == "b", opening=True, price=100, units=units)
            for index, units in enumerate(opens)
            for c in ("a", "b")
        ]
        for index, (contracts, units) in enumerate(sequence):
            rows += [_contract_leg(f"close{index}-{c}", f"close{index}", c, 20 + index, buys=c == "a", opening=False, price=10, units=units) for c in contracts]

        result = build_combo_positions(rows)

        used: Counter[str] = Counter()
        commission: Counter[str] = Counter()
        for item, units in zip(result.combo_trades, opens, strict=True):
            closing: Counter[str] = Counter()
            for allocation in item.source_executions:
                name = str(allocation.execution_id)
                used[name] += allocation.quantity_used  # type: ignore[assignment]
                commission[name] += allocation.commission_used  # type: ignore[assignment]
                if name.startswith("close"):
                    closing[name[-1]] += allocation.quantity_used  # type: ignore[assignment]
            is_flat = closing["a"] == closing["b"] == units
            assert max(closing["a"], closing["b"]) <= units, sequence
            assert (item.trade_create.closed_at is not None) == is_flat, sequence
            assert item.trade_create.pnl == (0 if is_flat else None), sequence
        for row in result.fifo_executions:
            used[str(row.source_execution_id)] += row.quantity  # type: ignore[assignment]
            commission[str(row.source_execution_id)] += row.commission  # type: ignore[assignment]

        reported = {warning.split()[4].rstrip(":") for warning in result.warnings}
        for row in rows:
            if row.broker_order_id not in reported:
                # Each unit costs one, so both add up to the same number.
                assert used[str(row.source_execution_id)] == commission[str(row.source_execution_id)] == row.quantity, sequence
        singles = [sum(units for contracts, units in sequence if contracts == (c,)) for c in ("a", "b")]
        combo_units = 0
        for index, (contracts, units) in enumerate(sequence):
            if len(contracts) == 2:
                # A spread that single-leg closes made flat stays closed. Below this bound no spread can be flat.
                if min(singles) + combo_units < min(opens) and combo_units + units <= sum(opens):
                    assert f"close{index}" not in reported, sequence
                combo_units += units
