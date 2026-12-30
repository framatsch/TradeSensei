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

"""Spreads whose legs are closed with separate orders, by expiry or by exercise, through the real import."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncGenerator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.corporate_action import CorporateAction
from app.models.logical_execution import LogicalExecution
from app.models.trade import AssetClass, Direction, Trade
from app.schemas.execution import MergeExecutionsRequest, SplitExecutionRequest
from app.schemas.trade import TradeUpdate
from app.services.brokers.contracts import BrokerType
from app.services.execution import ExecutionService
from app.services.import_service import ImportService
from app.services.trade_service import TradeService
from tests.integration.test_open_protected_trade_close import _seed
from tests.integration.test_trade_edit_service import (
    BUYBACK,
    CLOSED_AT,
    EXPIRY,
    LONG_PUT,
    SALE,
    SHORT_PUT,
    World,
    _load_as_false_trades,
    _price,
    _put,
    _stock,
    _xml,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

_FLEX = (Path(__file__).resolve().parents[1] / "fixtures" / "ibkr" / "legged_close" / "exercised_spreads.xml").read_text()
_FLEX_ROWS = re.findall(r"<Trade .*?/>", _FLEX)

# The spread of all tests below: 500 put sold at 5.00, 495 put bought at 3.00.
OPEN = (_put("500", "101", "-1", "5.00", "03", "O", order="open"), _put("495", "102", "1", "3.00", "03", "O", order="open"))
CLOSE = (_put("500", "301", "1", "2.00", "17", "C", order="close"), _put("495", "302", "-1", "1.00", "17", "C", order="close"))


@pytest_asyncio.fixture()
async def world(db_session: AsyncSession) -> AsyncGenerator[World]:
    yield World(db_session, await _seed(db_session))


async def _open(world: World, *rows: str) -> uuid.UUID:
    await world.load(*(rows or OPEN))
    return (await world.trades())[0].id


async def _document(world: World, trade_id: uuid.UUID) -> None:
    trade = await world.session.get(Trade, trade_id)
    assert trade is not None
    trade.journal, trade.is_manually_edited = "My plan", True
    await world.session.flush()
    world.session.expunge_all()


async def _results(world: World, symbol: str = "SPY") -> list[tuple[bool, bool, str | None, str | None, int]]:
    """Return (is_combo, is_closed, pnl, net_pnl, number of legs) of each trade and check that no execution is unlinked."""
    world.session.expunge_all()
    unlinked = select(LogicalExecution.id).where(
        LogicalExecution.account_id == world.account_id, LogicalExecution.trade_id.is_(None), LogicalExecution.deleted.is_(False)
    )
    assert (await world.session.execute(unlinked)).all() == []

    def number(value: Decimal | None) -> str | None:
        return None if value is None else f"{value.normalize():f}"

    return [
        (trade.is_combo, trade.closed_at is not None, number(trade.pnl), number(trade.net_pnl), len(await world.legs(trade.id)))
        for trade in await world.trades(symbol)
    ]


# ── Real rows of an exercise ─────────────────────────────────────────────────


@pytest.mark.parametrize("way", ["one_file", "day_by_day", "row_by_row"])
async def test_exercised_spreads_match_the_broker_total(world: World, way: str) -> None:
    """Expected by hand.

    XLE spread: (0.65 - 0.08) * 100 - 0.11 * 100 = 46, commission 2.786239. Shares: (48.5 - 62.72) * 100 = -1422, commission 1.10021.
    XLU spread: (0.26 - 0.13) * 100 - 0.03 * 100 = 10, commission 2.2574356. Shares: (36 - 43.36) * 100 = -736, commission 1.07446.
    The broker reports 55.236061 - 1435.12251 = -1379.886449 for XLE and 11.500864 - 740.83276 = -729.331896 for XLU.
    """
    expected = {
        "XLE": [(True, True, "46", "43.213761", 4), (True, False, None, None, 2), (False, True, "-1422", "-1423.10021", 2)],
        "XLU": [(True, True, "10", "7.7425644", 4), (False, True, "-736", "-737.07446", 2)],
    }
    if way == "one_file":
        await world.load(*_FLEX_ROWS)
    elif way == "day_by_day":
        for day in ("15", "22", "23", "29"):
            await world.load(*[row for row in _FLEX_ROWS if f'dateTime="202612{day}' in row])
    else:
        for row in _FLEX_ROWS:
            await world.load(row)

    for _ in range(2):
        assert {symbol: await _results(world, symbol) for symbol in expected} == expected
        await world.load_unrelated()

    totals = {symbol: sum(Decimal(row[3] or 0) for row in rows) for symbol, rows in expected.items()}
    assert abs(totals["XLE"] - Decimal("-1379.886449")) < Decimal("0.00001")
    assert abs(totals["XLU"] - Decimal("-729.331896")) < Decimal("0.00001")


# ── Closing over several imports ─────────────────────────────────────────────


@pytest.mark.parametrize("overwrite", [False, True])
@pytest.mark.parametrize("documented", [False, True])
@pytest.mark.parametrize(
    ("closes", "pnl", "net_pnl"),
    [
        ((BUYBACK, SALE), "5", "2.4"),
        ((BUYBACK, EXPIRY), "0", "-1.95"),
        ((SALE, _put("500", "205", "1", "0", "18", "C", commission="0", order="")), "205", "203.05"),
    ],
    ids=["two_orders", "buyback_and_expiry", "sale_and_expiry"],
)
async def test_spread_closed_leg_by_leg(world: World, closes: tuple[str, str], pnl: str, net_pnl: str, documented: bool, overwrite: bool) -> None:
    spread_id = await _open(world)
    if documented:
        await _document(world, spread_id)

    await world.load(closes[0], overwrite_manually_edited=overwrite)
    assert await _results(world) == [(True, False, None, None, 3)]
    await world.load(closes[1], overwrite_manually_edited=overwrite)
    assert await _results(world) == [(True, True, pnl, net_pnl, 4)]

    for _ in range(3):
        await world.load_unrelated(overwrite_manually_edited=overwrite)
        assert await _results(world) == [(True, True, pnl, net_pnl, 4)]
    (trade,) = await world.trades()
    assert (trade.id, trade.journal) == (spread_id, "My plan" if documented else None)


async def test_false_trades_of_an_earlier_version_are_repaired_by_the_next_new_execution(world: World) -> None:
    spread_id = await _open(world)
    await _load_as_false_trades(world, spread_id, BUYBACK, SALE)
    before = await _results(world)
    assert len(before) == 3

    # Without a new execution nothing is rebuilt.
    options: dict[str, Any] = {"broker": BrokerType.IBKR, "portfolio_id": world.portfolio_id, "account_id": world.account_id, "user_id": world.user_id}
    result = await ImportService(world.session).import_trades(content=_xml(*OPEN, BUYBACK, SALE), filename="f.xml", **options)
    assert result.raw_transactions_created == 0
    assert await _results(world) == before

    await world.load_unrelated()

    assert await _results(world) == [(True, True, "5", "2.4", 4)]
    assert (await world.trades())[0].id == spread_id


async def test_documented_false_trade_is_left_alone(world: World) -> None:
    spread_id = await _open(world)
    (false_id,) = await _load_as_false_trades(world, spread_id, BUYBACK)
    await _document(world, false_id)
    before = await _results(world)

    for _ in range(2):
        await world.load_unrelated()

    assert await _results(world) == before
    assert before[0] == (True, False, None, None, 2)


async def test_spread_keeps_its_identity_when_a_false_trade_starts_in_the_same_second(world: World) -> None:
    """The false trade holds the close, the spread the opening. The opening decides which trade is kept."""
    spread_id = await _open(world)
    same_second = _put("500", "50", "1", "2.00", "03", "C")
    await _load_as_false_trades(world, spread_id, same_second)

    await world.load_unrelated()

    assert await _results(world) == [(True, False, None, None, 3)]
    assert (await world.trades())[0].id == spread_id


@pytest.mark.parametrize("documented", [False, True])
async def test_new_spread_on_the_contracts_of_a_closed_spread(world: World, documented: bool) -> None:
    first_id = await _open(world, *OPEN, BUYBACK, SALE)
    if documented:
        await _document(world, first_id)
    second = (_put("500", "401", "-1", "4.00", "19", "O", order="again"), _put("495", "402", "1", "2.50", "19", "O", order="again"))

    await world.load(*second)
    assert await _results(world) == [(True, True, "5", "2.4", 4), (True, False, None, None, 2)]
    await world.load(_put("500", "403", "1", "1.00", "20", "C"))
    await world.load(_put("495", "404", "-1", "0.50", "21", "C"))

    # (4 - 1) * 100 + (0.5 - 2.5) * 100
    assert await _results(world) == [(True, True, "5", "2.4", 4), (True, True, "100", "97.4", 4)]
    assert (await world.trades())[0].id == first_id


# ── A contract that is also held by a hand-closed spread ─────────────────────


async def test_expiry_of_an_open_and_a_hand_closed_spread_is_not_linked_in_part(world: World) -> None:
    """The row closes two contracts, but the open spread holds only one. Linking it would overclose the spread."""
    first_id = await _open(world)
    await world.close(first_id, prices=[_price(SHORT_PUT, "2"), _price(LONG_PUT, "0")])
    await world.load(_put("500", "111", "-1", "4.00", "13", "O", order="b"), _put("495", "112", "1", "2.00", "13", "O", order="b"))
    before = await _results(world)
    assert [row[1] for row in before] == [True, False]

    for rows in ((_put("495", "203", "-2", "0", "18", "C", commission="0", order=""),), None, None, None):
        await (world.load(*rows) if rows else world.load_unrelated())
        world.session.expunge_all()
        assert [(trade.is_combo, trade.closed_at is not None, len(await world.legs(trade.id))) for trade in await world.trades()] == [
            (True, True, 4),
            (True, False, 2),
        ]


async def _add_manual_buyback(world: World, spread_id: uuid.UUID, *, has_conid: bool) -> uuid.UUID:
    opening = await world.leg(spread_id, SHORT_PUT, "O")
    leg = LogicalExecution(
        user_id=world.user_id,
        account_id=world.account_id,
        trade_id=spread_id,
        symbol="SPY",
        conid=SHORT_PUT if has_conid else None,
        asset_class=AssetClass.OPTION,
        multiplier=100,
        strike=opening.strike,
        expiry=opening.expiry,
        option_type=opening.option_type,
        direction=Direction.LONG,
        quantity=1,
        price=2,
        executed_at=CLOSED_AT,
        origin="manual",
    )
    world.session.add(leg)
    await world.session.flush()
    return leg.id


@pytest.mark.parametrize("has_conid", [True, False])
async def test_manual_closing_leg_is_not_doubled_by_the_broker_row(world: World, has_conid: bool) -> None:
    spread_id = await _open(world)
    manual_id = await _add_manual_buyback(world, spread_id, has_conid=has_conid)
    await _document(world, spread_id)

    for rows in (BUYBACK, None, None):
        await (world.load(rows) if rows else world.load_unrelated())
        trade = await world.session.get(Trade, spread_id)
        assert trade is not None and trade.closed_at is None
        assert [leg.id for leg in await world.legs(spread_id) if leg.open_close != "O"] == [manual_id]

    await world.load(SALE)
    trade = await world.session.get(Trade, spread_id)
    assert trade is not None
    assert (trade.closed_at is not None, trade.pnl, len(await world.legs(spread_id))) == (True, 5, 4)


async def test_late_expiry_after_a_hand_close_changes_nothing(world: World) -> None:
    spread_id = await _open(world)
    await world.close(spread_id, prices=[_price(SHORT_PUT, "2"), _price(LONG_PUT, "0")])
    closed = await world.snapshot(spread_id)

    for rows in (EXPIRY, BUYBACK, None):
        await (world.load(rows) if rows else world.load_unrelated())
        assert await world.snapshot(spread_id) == closed
        assert len(await world.trades()) == 1


# ── Commission credit ────────────────────────────────────────────────────────


async def test_credit_is_divided_between_two_spreads(world: World) -> None:
    second = (_put("500", "111", "-2", "5.00", "04", "O", order="b"), _put("495", "112", "2", "3.00", "04", "O", order="b"))
    closing = (
        _put("500", "301", "3", "2.00", "17", "C", order="close", commission="0.30"),
        _put("495", "302", "-3", "1.00", "17", "C", order="close", commission="-0.90"),
    )

    await world.load(*OPEN, *second, *closing)

    # Per spread 300 - 200 = 100. Opening costs 1.30 each, the closing order costs 0.90 - 0.30 = 0.60 for three units.
    expected = [(True, True, "100", "98.5", 4), (True, True, "200", "198.3", 4)]
    assert await _results(world) == expected
    credits = [leg.commission for trade in await world.trades() for leg in await world.legs(trade.id) if leg.commission < 0]
    assert sorted(credits) == [Decimal("-0.2"), Decimal("-0.1")]
    for _ in range(2):
        await world.load_unrelated()
        assert await _results(world) == expected


# ── Re-aggregation ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("partly_closed", [False, True])
@pytest.mark.parametrize("action", ["corporate_action", "split", "delete_restore", "detach_reassign", "direction"])
async def test_open_spread_stays_open_after_a_change(world: World, action: str, partly_closed: bool) -> None:
    spread_id = await _open(world, *OPEN, *([BUYBACK] if partly_closed else []))
    legs = 3 if partly_closed else 2
    service = ExecutionService(world.session)
    long_leg = (await world.leg(spread_id, LONG_PUT, "O")).id

    async def is_open(count: int) -> bool:
        world.session.expunge_all()
        trade = await world.session.get(Trade, spread_id)
        assert trade is not None
        return (trade.closed_at, trade.pnl, trade.net_pnl, len(await world.legs(spread_id))) == (None, None, None, count)

    if action == "corporate_action":
        world.session.add(CorporateAction(user_id=world.user_id, symbol="SPY", date=date(2026, 8, 5), ratio=Decimal(2)))
        await world.session.flush()
        await service.re_aggregate_trade(spread_id, world.user_id)
    elif action == "split":
        await service.split_execution(long_leg, world.user_id, SplitExecutionRequest(quantity_a=Decimal("0.4"), quantity_b=Decimal("0.6")))
        legs += 1
    elif action == "delete_restore":
        await service.delete_execution(long_leg, world.user_id)
        if not partly_closed:
            assert await is_open(1)
        await service.restore_execution(long_leg, world.user_id)
    elif action == "detach_reassign":
        await service.detach_execution(long_leg, world.user_id)
        if not partly_closed:
            assert await is_open(1)
        await service.reassign_execution(long_leg, spread_id, world.user_id)
    else:
        await TradeService(world.session).update_trade(spread_id, TradeUpdate(direction=Direction.LONG), world.user_id)

    # Without its long leg a partly closed spread is flat and closes. It is never reopened by hand edits.
    if partly_closed and action in ("delete_restore", "detach_reassign"):
        trade = await world.session.get(Trade, spread_id, populate_existing=True)
        assert trade is not None and trade.closed_at is not None
    else:
        assert await is_open(legs)


async def test_split_leg_keeps_its_contract_terms(world: World) -> None:
    spread_id = await _open(world)
    leg = await world.leg(spread_id, LONG_PUT, "O")
    terms = (leg.strike, leg.expiry, leg.option_type, leg.open_close)
    assert None not in terms

    await ExecutionService(world.session).split_execution(leg.id, world.user_id, SplitExecutionRequest(quantity_a=Decimal("0.4"), quantity_b=Decimal("0.6")))

    parts = [part for part in await world.legs(spread_id) if part.origin == "split"]
    assert [(part.strike, part.expiry, part.option_type, part.open_close) for part in parts] == [terms, terms]

    ids = [part.id for part in parts]
    await ExecutionService(world.session).merge_executions(world.user_id, MergeExecutionsRequest(execution_ids=ids, primary_id=ids[0]))
    (merged,) = [part for part in await world.legs(spread_id) if part.origin == "merged"]
    assert (merged.strike, merged.expiry, merged.option_type, merged.open_close, merged.quantity) == (*terms, 1)


async def test_closed_spread_is_not_reopened(world: World) -> None:
    first_id = await _open(world, *OPEN, *CLOSE)
    await ExecutionService(world.session).delete_execution((await world.leg(first_id, LONG_PUT, "C")).id, world.user_id)
    world.session.expunge_all()
    first = await world.session.get(Trade, first_id)
    assert first is not None and first.closed_at is not None


async def test_merge_closes_open_spreads(world: World) -> None:
    await world.load(_put("500", "111", "-1", "4.00", "19", "O", order="b"), _put("495", "112", "1", "2.00", "19", "O", order="b"))
    await world.load(_put("500", "121", "-1", "4.10", "20", "O", order="c"), _put("495", "122", "1", "2.10", "20", "O", order="c"))
    open_ids = [trade.id for trade in await world.trades() if trade.closed_at is None]
    assert len(open_ids) == 2
    merged = await TradeService(world.session).merge_trades(open_ids, world.user_id, world.portfolio_id)
    assert merged.closed_at is not None


@pytest.mark.parametrize("rows", [OPEN + CLOSE, (*OPEN, BUYBACK, SALE)], ids=["combo_order", "single_orders"])
async def test_import_and_re_aggregation_give_the_same_result(world: World, rows: tuple[str, ...]) -> None:
    spread_id = await _open(world, *rows)
    imported = await _results(world)

    await ExecutionService(world.session).re_aggregate_trade(spread_id, world.user_id)
    await world.session.flush()

    assert await _results(world) == imported


async def test_shares_of_another_contract_are_not_affected(world: World) -> None:
    await world.load(*OPEN, _stock("SPY", "7", "501", "100", "600", "04", "O"), BUYBACK, SALE, _stock("SPY", "7", "502", "-100", "610", "19", "C"))

    assert await _results(world) == [(True, True, "5", "2.4", 4), (False, True, "1000", "998", 2)]
