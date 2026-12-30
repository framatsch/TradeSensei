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

"""Spreads closed in several orders stay correct across imports.

Every scenario runs through the real import. The expected result comes from the
reference model of the unit harness, so both layers share one definition.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.test_protected_split_families import _Fill, _other, _State, _World, _world
from tests.unit.test_combo_partial_close_harness import match_oldest_first, unit_pnls

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


def _order(name: str, day: int, units: int, effect: str, pnls: tuple[Decimal, Decimal] = (Decimal(0), Decimal(0))) -> tuple[_Fill, _Fill]:
    """Return the two legs of one spread order; an opening order sells the 500 put at 5 and buys the 495 put at 3.

    The closing prices give *pnls*. The broker value contradicts them, so a test fails when it is used.
    """
    sign = -1 if effect == "O" else 1
    short_price, long_price = str(Decimal(5) - pnls[0] / 100), str(Decimal(3) + pnls[1] / 100)
    broker_pnl = "0" if effect == "O" else str(-units)
    return (
        _Fill(1000 + day, f"{day:02d}", sign * units, short_price, effect, broker_pnl, symbol="SPY", conid=1, order=name, strike=500),
        _Fill(2000 + day, f"{day:02d}", -sign * units, long_price, effect, broker_pnl, symbol="SPY", conid=2, order=name, strike=495),
    )


def _orders(opens: tuple[int, ...], closes: tuple[int, ...]) -> list[tuple[_Fill, _Fill]]:
    return [
        *(_order(f"o{index}", 1 + index, units, "O") for index, units in enumerate(opens)),
        *(_order(f"c{index}", 5 + index, units, "C", unit_pnls(index)) for index, units in enumerate(closes)),
    ]


def _single_fills(order: tuple[_Fill, _Fill]) -> list[_Fill]:
    """Return the same order executed in fills of one contract each."""
    fills = []
    for leg in order:
        units = abs(leg.quantity)
        for number in range(units):
            fills.append(replace(leg, key=leg.key * 10 + number, quantity=leg.quantity // units, pnl=str(Decimal(leg.pnl) / units)))
    return fills


def _expected(opens: tuple[int, ...], closes: tuple[int, ...]) -> list[_State]:
    states = []
    for spread in match_oldest_first(opens, closes):
        pnl = net_pnl = None
        if spread.is_closed:
            pnl = sum((sum(unit_pnls(index)) * units for index, units in spread.closes.items()), Decimal(0))
            # One per fill: two opening fills plus the share of the closing fills.
            commission = 2 + sum((Decimal(2 * units) / closes[index] for index, units in spread.closes.items()), Decimal(0))
            net_pnl = round(pnl - commission, 6)
        states.append(_State("closed" if spread.is_closed else "open", None, pnl, net_pnl, Decimal(2 * spread.size), Decimal(2 * spread.closed_units)))  # type: ignore[arg-type]
    return states


async def _state(world: _World) -> list[_State]:
    return [state._replace(pnl=None if state.pnl is None else round(state.pnl, 6)) for state in await world.state("SPY")]


_FLOWS = [
    ((2,), (1,)),
    ((2,), (1, 1)),
    ((3,), (1, 1, 1)),
    ((3,), (2, 1)),
    ((3,), (1, 2)),
    ((1, 1), (1,)),
    ((2, 1), (1, 2)),
    ((2, 2), (1, 3)),
    ((2, 2), (3, 1)),
    ((2,), (2,)),
]
_IDS = ["open_" + "-".join(map(str, opens)) + "_close_" + "-".join(map(str, closes)) for opens, closes in _FLOWS]


@pytest.mark.parametrize(("opens", "closes"), _FLOWS, ids=_IDS)
async def test_partial_close_in_one_import(db_session: AsyncSession, opens: tuple[int, ...], closes: tuple[int, ...]) -> None:
    world = await _world(db_session)
    fills = [fill for order in _orders(opens, closes) for fill in order]

    result = await world.run_import(*fills)

    assert result.warnings == []
    assert await _state(world) == _expected(opens, closes)
    await world.run_import(*fills, _other(1))
    assert await _state(world) == _expected(opens, closes)


@pytest.mark.parametrize("cumulative", [True, False], ids=["full_file", "new_rows_only"])
@pytest.mark.parametrize("documented", [False, True], ids=["plain", "documented"])
@pytest.mark.parametrize(("opens", "closes"), _FLOWS, ids=_IDS)
async def test_partial_close_order_by_order(
    db_session: AsyncSession, opens: tuple[int, ...], closes: tuple[int, ...], documented: bool, cumulative: bool
) -> None:
    """Import after every single order; the state is right at each step."""
    world = await _world(db_session)
    orders = _orders(opens, closes)
    seen: list[_Fill] = []
    ids: list[object] = []
    for step, order in enumerate(orders, start=1):
        seen.extend(order)
        result = await world.run_import(*(seen if cumulative else order))
        now_open, now_closed = opens[:step], closes[: max(0, step - len(opens))]
        assert await _state(world) == _expected(now_open, now_closed), f"after order {step}"
        assert result.warnings == [], f"after order {step}"

        trades = await world.trades("SPY")
        assert all(trade.is_combo for trade in trades)
        assert [trade.id for trade in trades][: len(ids)] == ids, "a spread changed its identity"
        ids = [trade.id for trade in trades]
        if documented:
            assert [trade.journal for trade in trades][:-1] == ["documented"] * (len(trades) - 1)
            for trade in trades:
                await world.document(trade)

    for later in (1, 2):
        await world.run_import(*seen, *[_other(n) for n in range(1, later + 1)])
        assert await _state(world) == _expected(opens, closes)
        assert [trade.id for trade in await world.trades("SPY")] == ids


@pytest.mark.parametrize("documented", [False, True], ids=["plain", "documented"])
async def test_overwrite_import_keeps_partly_closed_spread_open(db_session: AsyncSession, documented: bool) -> None:
    world = await _world(db_session)
    first, second, third = _orders((2,), (1, 1))
    await world.run_import(*first, *second)
    if documented:
        await world.document((await world.trades("SPY"))[0])

    await world.run_import(*first, *second, overwrite=True)
    assert await _state(world) == _expected((2,), (1,))

    await world.run_import(*first, *second, *third)
    assert await _state(world) == _expected((2,), (1, 1))


async def test_later_import_reopens_spread_that_was_closed_too_early(db_session: AsyncSession) -> None:
    """A wrong close date from an earlier version disappears with the next rebuild."""
    world = await _world(db_session)
    first, second = _orders((2,), (1,))
    await world.run_import(*first, *second)
    trade = (await world.trades("SPY"))[0]
    trade.closed_at = (await world.legs(trade.id))[-1].executed_at
    trade.pnl, trade.net_pnl = Decimal("100"), Decimal("96")
    await db_session.flush()

    await world.run_import(*first, *second, _other(1))

    assert await _state(world) == _expected((2,), (1,))


@pytest.mark.parametrize("documented", [(0,), (1,), (0, 1)], ids=["first", "second", "both"])
@pytest.mark.parametrize(("opens", "closes"), [((2, 2), (3, 1)), ((2, 2), (1, 3)), ((2, 1), (1, 2)), ((3, 2), (2, 2, 1))])
async def test_shared_close_does_not_fragment(db_session: AsyncSession, opens: tuple[int, ...], closes: tuple[int, ...], documented: tuple[int, ...]) -> None:
    """Later imports neither move nor divide the share of a documented spread."""
    world = await _world(db_session)
    orders = _orders(opens, closes)
    before_last = [fill for order in orders[:-1] for fill in order]
    await world.run_import(*before_last)
    executions = await world.live_executions()
    trades = await world.trades("SPY")
    for index in documented:
        await world.document(trades[index], f"plan {index}")

    for later in (1, 2, 3):
        await world.run_import(*before_last, *[_other(n) for n in range(1, later + 1)])
        assert await _state(world) == _expected(opens, closes[:-1])
        assert await world.live_executions() == executions

    result = await world.run_import(*before_last, *orders[-1])
    assert result.warnings == []
    assert await _state(world) == _expected(opens, closes)
    assert [trade.journal for trade in await world.trades("SPY")] == [f"plan {index}" if index in documented else None for index in range(len(opens))]


async def test_older_order_imported_later_does_not_take_documented_close(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    known = [*_order("o1", 2, 2, "O"), *_order("o2", 3, 2, "O"), *_order("c0", 8, 3, "C", unit_pnls(0))]
    await world.run_import(*known)
    documented = (await world.trades("SPY"))[1]
    await world.document(documented, "plan")

    await world.run_import(*_order("o0", 1, 2, "O"), *known)

    trades = await world.trades("SPY")
    assert [(state.status, state.closing) for state in await _state(world)] == [("closed", 4), ("open", 0), ("open", 2)]
    assert [trade.journal for trade in trades] == [None, None, "plan"]
    assert trades[2].id == documented.id


@pytest.mark.parametrize("documented", [(0,), (1,), (0, 1)], ids=["first", "second", "both"])
@pytest.mark.parametrize(("opens", "closes"), [((2, 2), (3, 1)), ((1, 3), (3, 1)), ((2, 5), (6, 1))])
async def test_shared_close_in_single_fills_is_not_disturbed_by_rounding(
    db_session: AsyncSession, opens: tuple[int, ...], closes: tuple[int, ...], documented: tuple[int, ...]
) -> None:
    """Shares such as one third are stored rounded; their sum still counts as whole contracts."""
    world = await _world(db_session)
    orders = _orders(opens, closes)
    fills = [*(fill for order in orders[:-2] for fill in order), *_single_fills(orders[-2])]

    def outcome(states: list[_State]) -> list[tuple[str, Decimal | None, Decimal, Decimal]]:
        # Eight stored decimals per share leave the P&L about a millionth off.
        return [(state.status, None if state.pnl is None else round(state.pnl, 4), round(state.opening, 6), round(state.closing, 6)) for state in states]

    await world.run_import(*fills)
    executions = await world.live_executions()
    trades = await world.trades("SPY")
    for index in documented:
        await world.document(trades[index])
    for later in (1, 2, 3):
        await world.run_import(*fills, *[_other(n) for n in range(1, later + 1)], overwrite=later == 3)
        assert outcome(await _state(world)) == outcome(_expected(opens, closes[:-1]))
        assert await world.live_executions() == executions

    await world.run_import(*fills, *orders[-1])
    assert outcome(await _state(world)) == outcome(_expected(opens, closes))
