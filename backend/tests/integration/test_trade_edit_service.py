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

"""Integration tests for closing trades and editing legs, followed by real imports."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.exceptions import ExecutionNotFoundError, TradeNotFoundError, TradeValidationError
from app.models.corporate_action import CorporateAction
from app.models.logical_execution import LogicalExecution
from app.models.taxonomy import Taxonomy
from app.models.trade import AssetClass, Direction, Trade
from app.models.trade_taxonomy import TradeTaxonomy
from app.repositories.account_repository import AccountRepository
from app.schemas.execution import LogicalExecutionUpdate
from app.schemas.note import TradeNoteCreate
from app.schemas.trade import TradeUpdate
from app.schemas.trade_edit import CloseTradeParams, EditTradeLegParams
from app.services.brokers.contracts import BrokerType
from app.services.cache_service import CacheService
from app.services.execution import ExecutionService
from app.services.import_service import ImportService
from app.services.note_service import NoteService
from app.services.trade_edit_service import TradeEditService
from app.services.trade_service import TradeService
from tests.integration.test_import_account_locking import _cleanup_user, _seed_user_account
from tests.integration.test_open_protected_trade_close import (
    _PUT_SPREAD_OPEN_AND_CLOSE_XML,
    _PUT_SPREAD_OPEN_XML,
    _assert_all_metadata_preserved,
    _attach_all_metadata,
    _seed,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

SHORT_PUT, LONG_PUT = "800001", "800002"
CLOSED_AT = datetime(2026, 8, 12, 15, tzinfo=UTC)
TOKEN_ID = uuid.uuid4()


def _xml(*rows: str) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="q" type="AF"><FlexStatements count="1">
<FlexStatement accountId="U3333333" fromDate="20260101" toDate="20261231" period="Annual"><Trades>{"".join(rows)}</Trades>
</FlexStatement></FlexStatements></FlexQueryResponse>""".encode()


def _stock(symbol: str, conid: str, transaction: str, quantity: str, price: str, day: str, open_close: str, pnl: str = "0") -> str:
    return f"""<Trade accountId="U3333333" currency="USD" assetCategory="STK" symbol="{symbol}" conid="{conid}" multiplier="1"
 tradeDate="202608{day}" dateTime="202608{day};100000" quantity="{quantity}" tradePrice="{price}" ibCommission="-1.00" netCash="0"
 openCloseIndicator="{open_close}" fifoPnlRealized="{pnl}" transactionID="{transaction}" brokerageOrderID="o{transaction}" />"""


def _put(
    strike: str,
    transaction: str,
    quantity: str,
    price: str,
    day: str,
    open_close: str,
    pnl: str = "0",
    *,
    commission: str = "-0.65",
    order: str | None = None,
    time: str = "150000",
) -> str:
    conid = {"500": SHORT_PUT, "495": LONG_PUT}[strike]
    return f"""<Trade accountId="U3333333" currency="USD" assetCategory="OPT" symbol="SPY   261218P00{strike}000" conid="{conid}" multiplier="100"
 tradeDate="202608{day}" dateTime="202608{day};{time}" quantity="{quantity}" tradePrice="{price}" ibCommission="{commission}" netCash="0"
 openCloseIndicator="{open_close}" fifoPnlRealized="{pnl}" transactionID="{transaction}"
 brokerageOrderID="{f"o{transaction}" if order is None else order}" />"""


BUYBACK = _put("500", "202", "1", "2.00", "10", "C", "298.70")
SALE = _put("495", "204", "-1", "0.05", "14", "C", "-296.30")
EXPIRY = _put("495", "203", "-1", "0", "18", "C", "-300.65", commission="0", order="")


class World:
    """One account with imports, edits, and assertions on their result."""

    def __init__(self, session: AsyncSession, seed: Sequence[Any]) -> None:
        self.session = session
        self.seed = seed
        self.user_id, self.portfolio_id, self.account_id = seed[0].id, seed[1].id, seed[2].id
        self.service = TradeEditService(session)
        self._unrelated = 900

    @asynccontextmanager
    async def _own_request(self) -> AsyncGenerator[None]:
        """Start and end with an empty session, as each MCP request does."""
        await self.session.flush()
        self.session.expunge_all()
        try:
            yield
        finally:
            self.session.expunge_all()

    async def load(self, *rows: str | bytes, **options: Any) -> None:
        """Import and make sure that at least one new execution came in, so that the rebuild really ran."""
        content = rows[0] if isinstance(rows[0], bytes) else _xml(*[str(row) for row in rows])
        result = await ImportService(self.session).import_trades(
            content=content,
            filename="f.xml",
            broker=BrokerType.IBKR,
            portfolio_id=self.portfolio_id,
            account_id=self.account_id,
            user_id=self.user_id,
            **options,
        )
        assert result.raw_transactions_created > 0
        self.session.expunge_all()

    async def load_unrelated(self, **options: Any) -> None:
        self._unrelated += 1
        await self.load(_stock("ZZZ", "9", str(self._unrelated), "1", "10", "20", "O"), **options)

    async def trades(self, symbol: str = "SPY") -> list[Trade]:
        stmt = select(Trade).where(Trade.account_id == self.account_id, Trade.symbol == symbol).order_by(Trade.opened_at, Trade.id)
        return list((await self.session.execute(stmt)).scalars().all())

    async def legs(self, trade_id: uuid.UUID) -> list[LogicalExecution]:
        stmt = (
            select(LogicalExecution)
            .where(LogicalExecution.trade_id == trade_id, LogicalExecution.deleted.is_(False))
            .order_by(LogicalExecution.executed_at, LogicalExecution.conid)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def leg(self, trade_id: uuid.UUID, conid: str | None, open_close: str) -> LogicalExecution:
        return next(leg for leg in await self.legs(trade_id) if leg.conid == conid and leg.open_close == open_close)

    async def snapshot(self, trade_id: uuid.UUID) -> dict[str, Any]:
        self.session.expunge_all()
        answer = await self.service.get_trade_legs(trade_id, self.user_id)
        return {"trade": answer["trade"], "legs": answer["legs"]}

    async def preview_close(self, trade_id: uuid.UUID, **arguments: Any) -> dict[str, Any]:
        params = CloseTradeParams.model_validate({"trade_id": trade_id, "closed_at": CLOSED_AT, **arguments})
        async with self._own_request():
            return await self.service.close_trade(params, self.user_id, TOKEN_ID)

    async def close(self, trade_id: uuid.UUID, **arguments: Any) -> dict[str, Any]:
        preview = await self.preview_close(trade_id, **arguments)
        assert preview["applied"] is False
        applied = await self.preview_close(trade_id, **arguments, confirm=preview["confirm"])
        assert applied["applied"] is True
        return applied

    async def preview_edit(self, leg_id: uuid.UUID, **arguments: Any) -> dict[str, Any]:
        params = EditTradeLegParams.model_validate({"leg_id": leg_id, **arguments})
        async with self._own_request():
            return await self.service.edit_trade_leg(params, self.user_id, TOKEN_ID)

    async def edit(self, leg_id: uuid.UUID, **arguments: Any) -> dict[str, Any]:
        preview = await self.preview_edit(leg_id, **arguments)
        applied = await self.preview_edit(leg_id, **arguments, confirm=preview["confirm"])
        assert applied["applied"] is True
        return applied


@pytest_asyncio.fixture()
async def world(db_session: AsyncSession) -> AsyncGenerator[World]:
    yield World(db_session, await _seed(db_session))


def _price(contract: str, price: str, commission: str = "0") -> dict[str, str]:
    return {"contract": contract, "price": price, "commission": commission}


async def _open_spread(world: World) -> uuid.UUID:
    await world.load(_PUT_SPREAD_OPEN_XML)
    (spread,) = await world.trades()
    return spread.id


async def _open_spread_with_buyback(world: World) -> tuple[uuid.UUID, uuid.UUID]:
    spread_id = await _open_spread(world)
    (buyback_id,) = await _load_as_false_trades(world, spread_id, BUYBACK)
    return spread_id, buyback_id


async def _load_as_false_trades(world: World, spread_id: uuid.UUID, *rows: str) -> list[uuid.UUID]:
    """Import single-leg closes and give each a trade of its own with the entry price 0.001.

    Versions before ``combo-positions`` covered single-leg closes did this. Such trades still exist and must stay closable.
    """
    await world.load(*rows)
    spread = await world.session.get(Trade, spread_id)
    assert spread is not None
    spread.closed_at = spread.pnl = spread.net_pnl = None
    false_trades = []
    for leg in await world.legs(spread_id):
        if leg.open_close != "C":
            continue
        false_trade = Trade(
            user_id=world.user_id,
            account_id=world.account_id,
            symbol=leg.symbol,
            broker_conid=leg.conid,
            asset_class=leg.asset_class,
            multiplier=leg.multiplier,
            currency=leg.currency,
            direction=Direction.SHORT if leg.direction == Direction.LONG else Direction.LONG,
            quantity=leg.quantity,
            entry_price=Decimal("0.001"),
            exit_price=leg.price,
            opened_at=leg.executed_at,
            closed_at=leg.executed_at + timedelta(seconds=1),
            commission=leg.commission,
            pnl=leg.pnl,
        )
        spread.commission -= leg.commission
        world.session.add(false_trade)
        await world.session.flush()
        leg.trade_id = false_trade.id
        false_trades.append(false_trade.id)
    await world.session.flush()
    world.session.expunge_all()
    return false_trades


async def _document(world: World, trade_id: uuid.UUID) -> dict[str, Any]:
    user, portfolio, _account, playbook, taxonomy, ann_def = world.seed
    trade = await world.session.get(Trade, trade_id)
    texts = {"journal": "Put spread thesis", "image_ref": f"tradesensei/trades/{world.user_id}/spread.png", "note_content": "Entry note"}
    await _attach_all_metadata(world.session, trade=trade, user=user, portfolio=portfolio, playbook=playbook, taxonomy=taxonomy, ann_def=ann_def, **texts)
    return {"trade_id": trade_id, "playbook_id": playbook.id, "taxonomy_id": taxonomy.id, "ann_def_id": ann_def.id, **texts}


# ── close_trade ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("overwrite", [False, True])
async def test_close_with_imported_buyback_survives_later_imports(world: World, overwrite: bool) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    documentation = await _document(world, spread_id)

    answer = await world.close(spread_id, closing_trade_ids=[buyback_id], prices=[_price(LONG_PUT, "0")])

    assert (answer["after"]["pnl"], answer["after"]["net_pnl"]) == ("0", "-1.95")
    closed = await world.snapshot(spread_id)
    assert closed["trade"]["closed_at"] == CLOSED_AT.isoformat()
    assert len(closed["legs"]) == 4
    for rows in (None, EXPIRY, SALE, None):
        if rows is None:
            await world.load_unrelated(overwrite_manually_edited=overwrite)
        else:
            await world.load(rows, overwrite_manually_edited=overwrite)
        assert [trade.id for trade in await world.trades()] == [spread_id]
        assert await world.snapshot(spread_id) == closed
        await _assert_all_metadata_preserved(world.session, **documentation)


@pytest.mark.parametrize("overwrite", [False, True])
async def test_close_before_buyback_is_imported(world: World, overwrite: bool) -> None:
    spread_id = await _open_spread(world)

    answer = await world.close(spread_id, prices=[_price(SHORT_PUT, "2.00", "0.65"), _price(LONG_PUT, "0")])

    assert (answer["after"]["pnl"], answer["after"]["net_pnl"], len(answer["after"]["legs"])) == ("0", "-1.95", 4)
    closed = await world.snapshot(spread_id)
    for rows in (BUYBACK, EXPIRY):
        await world.load(rows, overwrite_manually_edited=overwrite)
        await world.load_unrelated(overwrite_manually_edited=overwrite)
        assert [trade.id for trade in await world.trades()] == [spread_id]
        assert await world.snapshot(spread_id) == closed
    unlinked = (await world.service.get_trade_legs(spread_id, world.user_id))["unlinked_executions"]
    assert [(item["contract"], item["price"]) for item in unlinked] == [(SHORT_PUT, "2"), (LONG_PUT, "0")]


async def test_close_with_two_separate_closing_trades(world: World) -> None:
    spread_id = await _open_spread(world)
    buyback_id, sale_id = await _load_as_false_trades(world, spread_id, BUYBACK, SALE)

    answer = await world.close(spread_id, closing_trade_ids=[buyback_id, sale_id], closed_at=None)

    assert [leg["origin"] for leg in answer["after"]["legs"]] == ["imported"] * 4
    assert answer["after"]["pnl"] == "5"
    closed = await world.snapshot(spread_id)
    await world.load_unrelated()
    assert [trade.id for trade in await world.trades()] == [spread_id]
    assert await world.snapshot(spread_id) == closed


async def test_close_trade_that_was_merged_in_web_ui(world: World) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    await TradeService(world.session).merge_trades([spread_id, buyback_id], world.user_id, world.portfolio_id)
    (merged,) = await world.trades()
    assert merged.closed_at is not None

    answer = await world.close(merged.id, prices=[_price(LONG_PUT, "0")])

    assert (answer["after"]["pnl"], len(answer["after"]["legs"])) == ("0", 4)


async def test_close_names_second_trade_with_same_contract(world: World) -> None:
    spread_id = await _open_spread(world)
    await world.load(_put("495", "302", "1", "2.50", "11", "O"))
    (other_id,) = [trade.id for trade in await world.trades() if trade.id != spread_id]
    (buyback_id,) = await _load_as_false_trades(world, spread_id, BUYBACK)

    answer = await world.close(spread_id, closing_trade_ids=[buyback_id], prices=[_price(LONG_PUT, "0")])

    assert answer["warnings"] == [f"Trade {other_id} also holds contract {LONG_PUT}. It is not changed."]
    closed = await world.snapshot(spread_id)
    await world.load(SALE)
    trades = {trade.id: trade for trade in await world.trades()}
    assert trades.keys() == {spread_id, other_id}
    assert trades[other_id].closed_at is not None
    assert await world.snapshot(spread_id) == closed


async def test_close_warns_about_closing_trade_that_was_not_stated(world: World) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)

    preview = await world.preview_close(spread_id, prices=[_price(SHORT_PUT, "2"), _price(LONG_PUT, "0")])

    assert len(preview["warnings"]) == 1
    assert str(buyback_id) in preview["warnings"][0]
    assert "counts twice" in preview["warnings"][0]


async def test_close_same_second_keeps_the_given_trade(world: World) -> None:
    await world.load(_PUT_SPREAD_OPEN_XML)
    (spread,) = await world.trades()
    (buyback_id,) = await _load_as_false_trades(world, spread.id, _put("500", "202", "1", "2.00", "01", "C", "298.70", time="140000"))
    (spread,) = [trade for trade in await world.trades() if trade.id != buyback_id]
    buyback = await world.session.get(Trade, buyback_id)
    assert buyback is not None and buyback.opened_at == spread.opened_at

    await world.close(spread.id, closing_trade_ids=[buyback_id], prices=[_price(LONG_PUT, "0")])

    assert [trade.id for trade in await world.trades()] == [spread.id]


async def test_close_partly_closed_contract(world: World) -> None:
    await world.load(
        _put("500", "1", "-3", "5.00", "01", "O", order="a"),
        _put("495", "2", "2", "3.00", "01", "O", order="a"),
        _put("495", "3", "1", "3.60", "02", "O", order="b"),
        _put("495", "4", "-1", "3.10", "03", "C", "8.70", order="c"),
    )
    trades = await world.trades()
    spread_id = trades[0].id
    if len(trades) > 1:
        await TradeService(world.session).merge_trades([trade.id for trade in trades], world.user_id, world.portfolio_id)
        spread_id = (await world.trades())[0].id

    answer = await world.close(spread_id, prices=[_price(SHORT_PUT, "0"), _price(LONG_PUT, "0")])

    manual = {leg["contract"]: leg for leg in answer["after"]["legs"] if leg["origin"] == "manual"}
    assert (manual[LONG_PUT]["quantity"], manual[LONG_PUT]["pnl"]) == ("2", "-660")
    assert (manual[SHORT_PUT]["quantity"], manual[SHORT_PUT]["pnl"]) == ("3", "1500")


@pytest.mark.parametrize("with_conid", [True, False])
@pytest.mark.parametrize("option", [True, False])
async def test_close_trade_with_single_contract(world: World, with_conid: bool, option: bool) -> None:
    symbol = "SPY" if option else "AAA"
    await world.load(_put("495", "1", "1", "3.00", "01", "O") if option else _stock("AAA", "7", "1", "100", "10", "01", "O"))
    (trade,) = await world.trades(symbol)
    if not with_conid:
        (leg,) = await world.legs(trade.id)
        leg.conid = None
        await world.session.flush()
    (contract,) = (await world.service.get_trade_legs(trade.id, world.user_id))["open_contracts"]

    answer = await world.close(trade.id, prices=[_price(contract["contract"], "2" if option else "12")])

    assert answer["after"]["pnl"] == ("-100" if option else "200")
    closed = await world.snapshot(trade.id)
    await world.load_unrelated()
    assert [item.id for item in await world.trades(symbol)] == [trade.id]
    assert await world.snapshot(trade.id) == closed


async def test_close_lists_lost_documentation_and_keeps_journal_and_tags(world: World) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    tags = [Taxonomy(user_id=world.user_id, name=f"tag-{number}", scope="trades", color_hex="#10B981") for number in range(3)]
    world.session.add_all(tags)
    await world.session.flush()
    world.session.add_all([TradeTaxonomy(trade_id=buyback_id, taxonomy_id=tag.id) for tag in tags])
    await TradeService(world.session).update_trade(
        buyback_id,
        TradeUpdate(journal="Bought back early", user_rating=4, stop_loss=Decimal(1), take_profit=Decimal(2), tradingview_link="https://example.com/x"),
        world.user_id,
        world.portfolio_id,
    )
    await NoteService(world.session).add_note(buyback_id, TradeNoteCreate(content="n"), world.user_id)
    world.session.expunge_all()

    answer = await world.close(spread_id, closing_trade_ids=[buyback_id], prices=[_price(LONG_PUT, "0")])

    (warning,) = answer["warnings"]
    for lost in ("1 notes", "rating", "chart link", "stop loss", "take profit"):
        assert lost in warning
    assert answer["after"]["tags"] == ["tag-0", "tag-1", "tag-2"]
    world.session.expunge_all()
    (spread,) = await world.trades()
    assert spread.journal == "Bought back early"
    names = (await world.session.execute(select(TradeTaxonomy.taxonomy_id).where(TradeTaxonomy.trade_id == spread_id))).scalars().all()
    assert set(names) == {tag.id for tag in tags}


async def test_close_refuses_prices_that_do_not_match_open_contracts(world: World) -> None:
    spread_id = await _open_spread(world)
    before = await world.snapshot(spread_id)

    for prices in ([_price(LONG_PUT, "0")], [_price(SHORT_PUT, "1"), _price(LONG_PUT, "0"), _price("1", "0")], []):
        with pytest.raises(TradeValidationError, match=rf"{SHORT_PUT} \(SHORT 1\), {LONG_PUT} \(LONG 1\)"):
            await world.preview_close(spread_id, prices=prices)

    assert await world.snapshot(spread_id) == before


@pytest.mark.parametrize("moment", [datetime(2026, 7, 1, tzinfo=UTC), datetime(2099, 1, 1, tzinfo=UTC)])
async def test_close_refuses_time_before_opening_or_in_future(world: World, moment: datetime) -> None:
    spread_id = await _open_spread(world)
    with pytest.raises(TradeValidationError, match="closed_at must lie"):
        await world.preview_close(spread_id, prices=[_price(SHORT_PUT, "2"), _price(LONG_PUT, "0")], closed_at=moment)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"open_close": "O"}, "not a pure closing leg"),
        ({"open_close": None}, "not a pure closing leg"),
        ({"is_mixed_execution": True}, "not a pure closing leg"),
        ({"origin": "split"}, "divided between trades"),
        ({"conid": "1", "strike": Decimal(490)}, "not open in the trade"),
        ({"direction": Direction.SHORT}, "same direction"),
        ({"quantity": Decimal(2)}, "counts its P&L a second time"),
        ({"executed_at": datetime(2026, 7, 1, tzinfo=UTC)}, "before contract 800001 was opened"),
    ],
)
async def test_close_refuses_closing_trade_that_does_not_fit(world: World, change: dict[str, Any], reason: str) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    (leg,) = await world.legs(buyback_id)
    for name, value in change.items():
        setattr(leg, name, value)
    await world.session.flush()

    with pytest.raises(TradeValidationError, match=reason):
        await world.preview_close(spread_id, closing_trade_ids=[buyback_id], prices=[_price(LONG_PUT, "0")])

    assert len(await world.trades()) == 2


@pytest.mark.parametrize("pnl", [Decimal(0), None])
async def test_close_accepts_closing_trade_without_broker_pnl(world: World, pnl: Decimal | None) -> None:
    """The broker reports no P&L for an exercised leg. The result comes from the prices."""
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    (leg,) = await world.legs(buyback_id)
    leg.pnl = pnl
    await world.session.flush()

    answer = await world.close(spread_id, closing_trade_ids=[buyback_id], prices=[_price(LONG_PUT, "0")])

    assert (answer["after"]["pnl"], answer["after"]["net_pnl"]) == ("0", "-1.95")


async def test_close_refuses_trade_that_cannot_be_closed(world: World) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    arguments: dict[str, Any] = {"closing_trade_ids": [buyback_id], "prices": [_price(LONG_PUT, "0")]}

    action = CorporateAction(user_id=world.user_id, symbol="SPY", date=date(2026, 8, 5), ratio=Decimal(2))
    world.session.add(action)
    await world.session.flush()
    with pytest.raises(TradeValidationError, match="corporate action"):
        await world.preview_close(spread_id, **arguments)
    assert "corporate action" in (await world.service.get_trade_legs(spread_id, world.user_id))["not_closable_reason"]
    await world.session.delete(action)

    leg = await world.leg(spread_id, LONG_PUT, "O")
    leg.conid, leg.strike = None, None
    await world.session.flush()
    with pytest.raises(ValueError, match="cannot be assigned to a contract"):
        await world.preview_close(spread_id, **arguments)
    leg = next(item for item in await world.legs(spread_id) if item.conid is None)
    leg.conid, leg.strike = LONG_PUT, Decimal(495)
    await world.session.flush()

    await world.close(spread_id, **arguments)
    with pytest.raises(TradeValidationError, match="no open contract"):
        await world.preview_close(spread_id, prices=[_price(LONG_PUT, "0")])


async def test_spread_with_divided_closing_leg_is_neither_closed_nor_edited(world: World) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    await TradeService(world.session).merge_trades([spread_id, buyback_id], world.user_id, world.portfolio_id)
    share = await world.leg(spread_id, SHORT_PUT, "C")
    share.origin = "split"
    other = await world.leg(spread_id, LONG_PUT, "O")

    with pytest.raises(TradeValidationError, match="divided between trades"):
        await world.preview_close(spread_id, prices=[_price(LONG_PUT, "0")])
    for leg in (share, other):
        with pytest.raises(TradeValidationError, match="divided between trades"):
            await world.preview_edit(leg.id, commission="1")


# ── Preview, confirmation, ownership, audit ──────────────────────────────────


async def test_preview_stores_nothing_and_confirm_stores_the_previewed_result(world: World) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    before = await world.snapshot(spread_id)
    arguments: dict[str, Any] = {"closing_trade_ids": [buyback_id], "prices": [_price(LONG_PUT, "0")]}

    preview = await world.preview_close(spread_id, **arguments)

    assert await world.snapshot(spread_id) == before
    assert len(await world.trades()) == 2
    applied = await world.preview_close(spread_id, **arguments, confirm=preview["confirm"])
    assert applied["confirm"] is None
    known = {leg["id"] for leg in before["legs"]}
    for answer in (preview, applied):
        for leg in answer["after"]["legs"]:
            leg["id"] = leg["id"] if leg["id"] in known else None
    assert applied["after"] == preview["after"]


async def test_confirm_after_changed_data_returns_new_preview(world: World) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    arguments: dict[str, Any] = {"closing_trade_ids": [buyback_id], "prices": [_price(LONG_PUT, "0")]}
    preview = await world.preview_close(spread_id, **arguments)
    await NoteService(world.session).add_note(buyback_id, TradeNoteCreate(content="Added in between"), world.user_id)
    world.session.expunge_all()

    second = await world.preview_close(spread_id, **arguments, confirm=preview["confirm"])

    assert second["applied"] is False
    assert second["confirm"] not in (None, preview["confirm"])
    assert len(await world.trades()) == 2
    assert (await world.preview_close(spread_id, **arguments, confirm=second["confirm"]))["applied"] is True


async def test_error_in_later_step_stores_nothing(world: World) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    arguments: dict[str, Any] = {"closing_trade_ids": [buyback_id], "prices": [_price(LONG_PUT, "0")]}
    code = (await world.preview_close(spread_id, **arguments))["confirm"]
    before = await world.snapshot(spread_id)

    with patch.object(ExecutionService, "re_aggregate_trade", AsyncMock(side_effect=RuntimeError("late failure"))), pytest.raises(RuntimeError):
        await world.preview_close(spread_id, **arguments, confirm=code)

    assert await world.snapshot(spread_id) == before
    assert {trade.id for trade in await world.trades()} == {spread_id, buyback_id}


async def test_trades_of_another_user_are_not_found(world: World, db_session: AsyncSession) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    leg_id = (await world.legs(spread_id))[0].id
    stranger = World(db_session, await _seed(db_session))
    own_id = await _open_spread_of_stranger(stranger)

    with pytest.raises(TradeNotFoundError):
        await stranger.service.get_trade_legs(spread_id, stranger.user_id)
    with pytest.raises(TradeNotFoundError):
        await stranger.preview_close(spread_id, prices=[_price(LONG_PUT, "0")])
    with pytest.raises(TradeNotFoundError):
        await stranger.preview_close(own_id, closing_trade_ids=[buyback_id])
    with pytest.raises(ExecutionNotFoundError):
        await stranger.preview_edit(leg_id, commission="1")


async def _open_spread_of_stranger(world: World) -> uuid.UUID:
    trade = Trade(user_id=world.user_id, account_id=world.account_id, symbol="SPY", direction=Direction.LONG, opened_at=CLOSED_AT, quantity=1, entry_price=1)
    world.session.add(trade)
    await world.session.flush()
    world.session.add(
        LogicalExecution(
            user_id=world.user_id,
            account_id=world.account_id,
            trade_id=trade.id,
            symbol="SPY",
            conid=SHORT_PUT,
            asset_class=AssetClass.OPTION,
            direction=Direction.LONG,
            quantity=1,
            price=1,
            executed_at=CLOSED_AT,
            origin="imported",
        )
    )
    await world.session.flush()
    return trade.id


async def test_close_refuses_time_before_contract_was_opened(world: World) -> None:
    await world.load(_put("500", "1", "-1", "5.00", "01", "O", order="a"), _put("495", "2", "1", "3.00", "01", "O", order="a"))
    (spread,) = await world.trades()
    (await world.leg(spread.id, LONG_PUT, "O")).executed_at = datetime(2026, 8, 5, 14, tzinfo=UTC)

    with pytest.raises(TradeValidationError, match=f"before the opening of contract {LONG_PUT}"):
        await world.preview_close(spread.id, prices=[_price(SHORT_PUT, "2"), _price(LONG_PUT, "0")], closed_at="2026-08-03T15:00:00Z")


async def test_close_accepts_known_contract_name_when_closing_trade_brings_conid(world: World) -> None:
    await world.load(_put("500", "1", "-2", "5.00", "01", "O", order="a"), _put("495", "2", "2", "3.00", "01", "O", order="a"))
    (spread,) = await world.trades()
    spread_id = spread.id
    for leg in await world.legs(spread_id):
        leg.conid = None
    world.session.add(
        partial := Trade(
            user_id=world.user_id,
            account_id=world.account_id,
            symbol="SPY",
            direction=Direction.LONG,
            asset_class=AssetClass.OPTION,
            quantity=1,
            entry_price=2,
            opened_at=CLOSED_AT,
            currency="USD",
        )
    )
    await world.session.flush()
    source = (await world.legs(spread_id))[0]
    for item in await world.legs(spread_id):
        source = item if item.strike == 500 else source
    world.session.add(
        LogicalExecution(
            user_id=world.user_id,
            account_id=world.account_id,
            trade_id=partial.id,
            symbol="SPY",
            conid=SHORT_PUT,
            asset_class=AssetClass.OPTION,
            multiplier=100,
            strike=source.strike,
            expiry=source.expiry,
            option_type=source.option_type,
            direction=Direction.LONG,
            quantity=1,
            price=2,
            executed_at=CLOSED_AT,
            open_close="C",
            origin="imported",
            pnl=300,
        )
    )
    await world.session.flush()
    partial_id = partial.id
    contracts = [item["contract"] for item in (await world.service.get_trade_legs(spread_id, world.user_id))["open_contracts"]]
    assert SHORT_PUT not in contracts

    answer = await world.close(spread_id, closing_trade_ids=[partial_id], prices=[_price(contract, "0") for contract in contracts])

    assert (answer["after"]["pnl"], len(answer["after"]["legs"])) == ("200", 5)


async def test_close_joins_journals_of_trades_opened_at_the_same_time_in_fixed_order(world: World) -> None:
    spread_id = await _open_spread(world)
    false_ids = await _load_as_false_trades(world, spread_id, BUYBACK, SALE)
    closing = [trade for trade in await world.trades() if trade.id in false_ids]
    for trade in closing:
        trade.opened_at, trade.journal = CLOSED_AT, f"Journal of {trade.id}"
    closing_ids = sorted(trade.id for trade in closing)

    await world.close(spread_id, closing_trade_ids=closing_ids[::-1])

    journal = (await world.trades())[0].journal or ""
    assert journal.index(f"Journal of {closing_ids[0]}") < journal.index(f"Journal of {closing_ids[1]}")


async def test_close_refuses_split_between_opening_and_an_earlier_partial_close(world: World) -> None:
    await world.load(_stock("AAA", "7", "1", "10", "200", "01", "O"))
    (trade,) = await world.trades("AAA")
    partial_close = LogicalExecution(
        user_id=world.user_id,
        account_id=world.account_id,
        trade_id=trade.id,
        symbol="AAA",
        conid="7",
        asset_class=AssetClass.EQUITY,
        direction=Direction.SHORT,
        quantity=4,
        price=110,
        executed_at=datetime(2026, 8, 10, 15, tzinfo=UTC),
        open_close="C",
        origin="manual",
    )
    world.session.add(partial_close)
    world.session.add(CorporateAction(user_id=world.user_id, symbol="AAA", date=date(2026, 8, 5), ratio=Decimal(2)))
    await world.session.flush()

    with pytest.raises(TradeValidationError, match="corporate action"):
        await world.preview_close(trade.id, prices=[_price("7", "115")], closed_at="2026-08-04T15:00:00Z")


async def test_audit_and_cache_only_for_applied_edits(world: World) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    arguments: dict[str, Any] = {"closing_trade_ids": [buyback_id], "prices": [_price(LONG_PUT, "0")]}
    events: list[dict[str, Any]] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            events.append(json.loads(record.getMessage()))

    handler = _Capture()
    logging.getLogger("audit").addHandler(handler)
    try:
        with patch.object(CacheService, "invalidate_portfolio", AsyncMock()) as invalidate:
            preview = await world.preview_close(spread_id, **arguments)
            with pytest.raises(TradeValidationError):
                await world.preview_close(spread_id, closing_trade_ids=[buyback_id])
            assert events == []
            invalidate.assert_not_awaited()

            await world.preview_close(spread_id, **arguments, confirm=preview["confirm"])
            invalidate.assert_awaited_once_with(world.portfolio_id, world.user_id)
    finally:
        logging.getLogger("audit").removeHandler(handler)

    (event,) = events
    assert (event["action"], event["resource_id"]) == ("trade.closed", str(spread_id))
    assert "price" not in json.dumps(event)
    assert event["metadata"] == {"user_id": str(world.user_id), "trade_id": str(spread_id), "token_id": str(TOKEN_ID)}


async def test_edit_is_reported_as_stored_when_cache_cannot_be_cleared(world: World) -> None:
    leg = await world.leg(await _open_spread(world), SHORT_PUT, "O")

    with patch.object(CacheService, "invalidate_portfolio", AsyncMock(side_effect=ConnectionError)):
        answer = await world.edit(leg.id, price="5.10")

    assert answer["applied"] is True


async def test_leg_edit_follows_leg_to_the_trade_a_running_import_gave_it(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id, account_id = await _seed_user_account(factory)
    seed = [SimpleNamespace(id=user_id), SimpleNamespace(id=portfolio_id), SimpleNamespace(id=account_id)]
    rls = text(f"SET LOCAL app.current_user_id = '{user_id}'")  # noqa: S608
    try:
        async with factory() as session:
            await session.execute(rls)
            world = World(session, seed)
            await world.load(_stock("AAA", "7", "1", "100", "10", "01", "O"))
            (trade,) = await world.trades("AAA")
            leg_id = (await world.leg(trade.id, "7", "O")).id
            await session.commit()

        async with factory() as importing, factory() as editing:
            await importing.execute(rls)
            await AccountRepository(importing).lock_by_id(account_id, user_id, portfolio_id)
            await editing.execute(rls)
            edit = asyncio.create_task(World(editing, seed).preview_edit(leg_id, price="11"))
            await asyncio.sleep(0.3)
            assert not edit.done()

            rebuilt = Trade(
                user_id=user_id,
                account_id=account_id,
                symbol="AAA",
                direction=Direction.LONG,
                asset_class=AssetClass.EQUITY,
                quantity=100,
                entry_price=10,
                opened_at=trade.opened_at,
                currency="USD",
            )
            importing.add(rebuilt)
            await importing.flush()
            leg = await importing.get(LogicalExecution, leg_id)
            assert leg is not None
            leg.trade_id = rebuilt.id
            await importing.commit()
            preview = await asyncio.wait_for(edit, timeout=10)
            assert (preview["after"]["id"], preview["after"]["entry_price"]) == (str(rebuilt.id), "11")
            await editing.rollback()
    finally:
        await _cleanup_user(factory, user_id)


async def test_edit_waits_for_running_import(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id, account_id = await _seed_user_account(factory)
    seed = [SimpleNamespace(id=user_id), SimpleNamespace(id=portfolio_id), SimpleNamespace(id=account_id)]
    rls = text(f"SET LOCAL app.current_user_id = '{user_id}'")  # noqa: S608
    try:
        async with factory() as session:
            await session.execute(rls)
            trade_id = await _open_spread(World(session, seed))
            await session.commit()

        async with factory() as importing, factory() as editing:
            await importing.execute(rls)
            await AccountRepository(importing).lock_by_id(account_id, user_id, portfolio_id)
            await editing.execute(rls)
            close = asyncio.create_task(World(editing, seed).preview_close(trade_id, prices=[_price(LONG_PUT, "0")]))
            await asyncio.sleep(0.3)
            assert not close.done()

            # The import closes the short leg while the edit waits, so one price is now enough.
            importing.add(
                LogicalExecution(
                    user_id=user_id,
                    account_id=account_id,
                    trade_id=trade_id,
                    symbol="SPY",
                    conid=SHORT_PUT,
                    asset_class=AssetClass.OPTION,
                    multiplier=100,
                    direction=Direction.LONG,
                    quantity=1,
                    price=2,
                    executed_at=CLOSED_AT,
                    open_close="C",
                    origin="imported",
                    pnl=300,
                )
            )
            await importing.commit()
            preview = await asyncio.wait_for(close, timeout=10)
            assert len(preview["after"]["legs"]) == 4
            await editing.rollback()
    finally:
        await _cleanup_user(factory, user_id)


# ── get_trade_legs ───────────────────────────────────────────────────────────


async def test_get_trade_legs_of_open_spread(world: World) -> None:
    spread_id = await _open_spread(world)

    answer = await world.service.get_trade_legs(spread_id, world.user_id)

    assert len(answer["legs"]) == 2
    assert [(item["contract"], item["side"], item["quantity"], item["average_entry"]) for item in answer["open_contracts"]] == [
        (SHORT_PUT, "SHORT", "1", "5"),
        (LONG_PUT, "LONG", "1", "3"),
    ]
    assert answer["not_closable_reason"] is None


# ── edit_trade_leg ───────────────────────────────────────────────────────────


async def test_edit_closing_price_of_stock_trade_survives_import(world: World) -> None:
    await world.load(_stock("AAA", "7", "1", "100", "10", "01", "O"), _stock("AAA", "7", "2", "-100", "12", "05", "C", "198"))
    (trade,) = await world.trades("AAA")
    leg = await world.leg(trade.id, "7", "C")

    answer = await world.edit(leg.id, price="13")

    assert answer["after"]["pnl"] == "300"
    edited = await world.snapshot(trade.id)
    await world.load_unrelated()
    assert await world.snapshot(trade.id) == edited
    with pytest.raises(TradeValidationError, match="computed from its prices"):
        await world.preview_edit(leg.id, pnl="1")


async def test_edit_manual_closing_leg_after_real_sale(world: World) -> None:
    spread_id, buyback_id = await _open_spread_with_buyback(world)
    await world.close(spread_id, closing_trade_ids=[buyback_id], prices=[_price(LONG_PUT, "0")])
    await world.load(SALE)
    leg = await world.leg(spread_id, LONG_PUT, "C")

    answer = await world.edit(leg.id, price="0.05")

    assert (answer["before"]["pnl"], answer["after"]["pnl"]) == ("0", "5")
    with pytest.raises(TradeValidationError, match="computed from its prices"):
        await world.preview_edit(leg.id, pnl="-290")
    edited = await world.snapshot(spread_id)
    await world.load_unrelated()
    assert await world.snapshot(spread_id) == edited


async def test_edit_leg_of_open_spread_keeps_it_open_until_import_closes_it(world: World) -> None:
    spread_id = await _open_spread(world)
    leg = await world.leg(spread_id, SHORT_PUT, "O")

    answer = await world.edit(leg.id, price="5.10")

    assert (answer["after"]["closed_at"], answer["after"]["pnl"], answer["after"]["net_pnl"]) == (None, None, None)
    await world.load_unrelated()
    (spread,) = await world.trades()
    assert (spread.id, spread.closed_at) == (spread_id, None)
    await world.load(_PUT_SPREAD_OPEN_AND_CLOSE_XML)
    (spread,) = await world.trades()
    assert spread.id == spread_id
    assert spread.closed_at is not None
    assert (await world.leg(spread_id, SHORT_PUT, "O")).price == Decimal("5.10")


async def test_web_ui_edit_keeps_partly_closed_spread_open(world: World) -> None:
    await world.load(
        _put("500", "1", "-2", "5.00", "01", "O", order="a"),
        _put("495", "2", "2", "3.00", "01", "O", order="a"),
        _put("500", "3", "1", "2.00", "05", "C", "298.70", order="b"),
        _put("495", "4", "-1", "1.00", "05", "C", "-201.30", order="b"),
    )
    (spread,) = await world.trades()
    assert spread.closed_at is None
    leg = await world.leg(spread.id, LONG_PUT, "O")

    await ExecutionService(world.session).update_execution(leg.id, world.user_id, LogicalExecutionUpdate(commission=Decimal(1)), world.portfolio_id)

    world.session.expunge_all()
    (spread,) = await world.trades()
    assert (spread.closed_at, spread.pnl, spread.net_pnl) == (None, None, None)
    assert (await world.leg(spread.id, LONG_PUT, "O")).commission == Decimal(1)
    assert spread.commission == Decimal("2.95")


async def test_edit_commission_quantity_and_time(world: World) -> None:
    await world.load(_stock("AAA", "7", "1", "100", "10", "01", "O"), _stock("AAA", "7", "2", "-100", "12", "05", "C", "198"))
    (trade,) = await world.trades("AAA")
    leg = await world.leg(trade.id, "7", "C")

    after = (await world.edit(leg.id, commission="3", executed_at="2026-08-06T15:00:00Z"))["after"]
    assert (after["pnl"], after["commission"], after["net_pnl"], after["closed_at"]) == ("200", "4", "196", "2026-08-06T15:00:00+00:00")
    after = (await world.edit(leg.id, quantity="60"))["after"]
    assert (after["closed_at"], [item["quantity"] for item in after["legs"]]) == (None, ["100", "60"])


async def test_edit_of_single_contract_refuses_more_closed_than_opened(world: World) -> None:
    await world.load(_stock("AAA", "7", "1", "100", "10", "01", "O"), _stock("AAA", "7", "2", "-100", "12", "05", "C", "198"))
    (trade,) = await world.trades("AAA")

    for open_close, quantity in (("C", "150"), ("O", "50")):
        leg = await world.leg(trade.id, "7", open_close)
        with pytest.raises(TradeValidationError, match="more would be closed than opened"):
            await world.preview_edit(leg.id, quantity=quantity)


async def test_overclosed_spread_can_be_repaired_leg_by_leg(world: World) -> None:
    await world.load(_PUT_SPREAD_OPEN_AND_CLOSE_XML)
    (spread,) = await world.trades()
    spread_id = spread.id
    for conid in (SHORT_PUT, LONG_PUT):
        (await world.leg(spread_id, conid, "C")).quantity = Decimal(3)

    for conid in (SHORT_PUT, LONG_PUT):
        leg = await world.leg(spread_id, conid, "C")
        with pytest.raises(TradeValidationError, match="more would be closed than opened"):
            await world.preview_edit(leg.id, quantity="4")
        await world.edit(leg.id, quantity="1")
    assert [leg.quantity for leg in await world.legs(spread_id)] == [1, 1, 1, 1]


@pytest.mark.parametrize("spread", [True, False])
async def test_edit_refuses_closing_time_before_opening(world: World, spread: bool) -> None:
    if spread:
        await world.load(_PUT_SPREAD_OPEN_AND_CLOSE_XML)
    else:
        await world.load(_stock("SPY", LONG_PUT, "1", "100", "10", "02", "O"), _stock("SPY", LONG_PUT, "2", "-100", "12", "05", "C", "198"))
    (trade,) = await world.trades()
    leg = await world.leg(trade.id, LONG_PUT, "C")

    with pytest.raises(TradeValidationError, match="closed before it was opened"):
        await world.preview_edit(leg.id, executed_at="2026-01-02T15:00:00Z")


async def test_edit_opening_leg_of_closed_contract_changes_the_result(world: World) -> None:
    await world.load(_PUT_SPREAD_OPEN_AND_CLOSE_XML)
    (spread,) = await world.trades()
    leg = await world.leg(spread.id, SHORT_PUT, "O")

    preview = await world.preview_edit(leg.id, price="6")

    assert Decimal(preview["after"]["pnl"]) == Decimal(preview["before"]["pnl"]) + 100
    assert preview["warnings"] == []
    with pytest.raises(TradeValidationError, match="more would be closed than opened"):
        await world.preview_edit(leg.id, quantity="0.5")


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"deleted": True}, ExecutionNotFoundError),
        ({"trade_id": None}, ExecutionNotFoundError),
        ({"origin": "split"}, TradeValidationError),
    ],
)
async def test_edit_refuses_leg_that_cannot_be_edited(world: World, change: dict[str, Any], error: type[Exception]) -> None:
    leg = await world.leg(await _open_spread(world), SHORT_PUT, "O")
    for name, value in change.items():
        setattr(leg, name, value)

    with pytest.raises(error):
        await world.preview_edit(leg.id, price="1")


async def test_edit_refuses_spread_with_leg_that_cannot_be_assigned(world: World) -> None:
    spread_id = await _open_spread(world)
    other = await world.leg(spread_id, LONG_PUT, "O")
    other.conid = other.strike = None

    with pytest.raises(ValueError, match="cannot be assigned to a contract"):
        await world.preview_edit((await world.leg(spread_id, SHORT_PUT, "O")).id, price="1")
