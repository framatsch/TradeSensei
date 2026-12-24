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

"""Documented trades and their siblings keep complete legs across later imports.

One broker execution can belong to several trades. The scenarios import such
executions, document some of the trades, and then run further imports. Each
scenario compares the economic state (status, quantity, P&L, leg sums) of all
trades before and after.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, NamedTuple

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import AccountType
from app.models.logical_execution import LogicalExecution
from app.models.trade import Direction, Trade
from app.models.trade_taxonomy import TradeTaxonomy
from app.repositories.execution import ExecutionRepository, ProtectedSplitFamilies
from app.schemas.trade import TradeUpdate
from app.services.brokers.contracts import BrokerType
from app.services.import_service import ImportService
from app.services.trade_service import TradeService
from tests.integration.test_open_protected_trade_close import _seed

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

_SCHWAB_ACCOUNT = "10000001"
_GENERIC_EFFECT = {"O": "OPEN", "C": "CLOSE", "C;O": "CLOSE_OPEN"}
_SCHWAB_EFFECT = {"O": "OPENING", "C": "CLOSING"}


@dataclass(frozen=True)
class _Fill:
    """One broker execution; ``quantity`` is negative for sales."""

    key: int
    day: str
    quantity: int
    price: str
    effect: str = "O"
    pnl: str = "0"
    symbol: str = "AAPL"
    conid: int = 265598
    order: str | None = None
    time: str = "150000"
    strike: int | None = None

    def ibkr(self) -> str:
        multiplier = 100 if self.strike else 1
        symbol = f"{self.symbol}   261218P00{self.strike}000" if self.strike else self.symbol
        return (
            f'<Trade accountId="U3333333" currency="USD" assetCategory="{"OPT" if self.strike else "STK"}" symbol="{symbol}" conid="{self.conid}" '
            f'multiplier="{multiplier}" tradeDate="202607{self.day}" dateTime="202607{self.day};{self.time}" quantity="{self.quantity}" '
            f'tradePrice="{self.price}" ibCommission="-1.00" netCash="{-self.quantity * Decimal(self.price) * multiplier - 1}" '
            f'openCloseIndicator="{self.effect}" fifoPnlRealized="{self.pnl}" buySell="{"BUY" if self.quantity > 0 else "SELL"}" '
            f'transactionID="{self.key}" brokerageOrderID="{self.order or self.key}" />'
        )

    def generic(self) -> dict[str, object]:
        return {
            "executed_at": f"2026-07-{self.day}T{self.time[:2]}:{self.time[2:4]}:{self.time[4:]}Z",
            "symbol": self.symbol,
            "asset_class": "EQUITY",
            "side": "BUY" if self.quantity > 0 else "SELL",
            "quantity": str(abs(self.quantity)),
            "price": self.price,
            "commission": "1",
            "currency": "USD",
            "external_id": f"F-{self.key}",
            "position_effect": _GENERIC_EFFECT[self.effect],
            **({"realized_pnl": self.pnl} if self.effect != "O" else {}),
        }

    def schwab(self) -> dict[str, object]:
        cost = -self.quantity * Decimal(self.price)
        return {
            "activityId": 900200000 + self.key,
            "time": f"2026-07-{self.day}T{self.time[:2]}:{self.time[2:4]}:{self.time[4:]}+0000",
            "accountNumber": _SCHWAB_ACCOUNT,
            "type": "TRADE",
            "status": "VALID",
            "orderId": 800200000 + self.key,
            "netAmount": float(cost - 1),
            "transferItems": [
                {"instrument": {"assetType": "CURRENCY", "symbol": "CURRENCY_USD"}, "amount": 1.0, "cost": -1.0, "feeType": "COMMISSION"},
                {
                    "instrument": {"assetType": "EQUITY", "symbol": self.symbol, "type": "COMMON_STOCK"},
                    "amount": float(self.quantity),
                    "cost": float(cost),
                    "price": float(self.price),
                    "positionEffect": _SCHWAB_EFFECT[self.effect],
                },
            ],
        }


def _content(broker: BrokerType, fills: tuple[_Fill, ...]) -> tuple[bytes, str]:
    if broker == BrokerType.IBKR:
        rows = "".join(fill.ibkr() for fill in fills)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?><FlexQueryResponse queryName="T" type="AF"><FlexStatements count="1">'
            '<FlexStatement accountId="U3333333" fromDate="20260101" toDate="20261231" period="Annual">'
            f"<Trades>{rows}</Trades></FlexStatement></FlexStatements></FlexQueryResponse>"
        )
        return xml.encode(), "trades.xml"
    if broker == BrokerType.GENERIC:
        return json.dumps({"format": "tradesensei.executions", "version": "1.0", "executions": [f.generic() for f in fills]}).encode(), "trades.json"
    payload: dict[str, Any] = {
        "fetchedAt": "2026-09-30T18:00:00Z",
        "dateRange": {"start": "2026-07-01T00:00:00.000Z", "end": "2026-09-30T23:59:59.000Z"},
        "accounts": [
            {"accountNumber": _SCHWAB_ACCOUNT, "accountHash": f"hash-{_SCHWAB_ACCOUNT}", "positions": [], "transactions": [f.schwab() for f in fills]}
        ],
    }
    return json.dumps(payload).encode(), "trades.json"


class _State(NamedTuple):
    """Economic state of one trade including the sums of its live legs."""

    status: str
    quantity: Decimal
    pnl: Decimal | None
    net_pnl: Decimal | None
    opening: Decimal
    closing: Decimal


def _closed(quantity: str, pnl: str, net_pnl: str) -> _State:
    qty = Decimal(quantity)
    return _State("closed", qty, Decimal(pnl), Decimal(net_pnl), qty, qty)


def _open(quantity: str) -> _State:
    return _State("open", Decimal(quantity), None, None, Decimal(quantity), Decimal("0"))


class _World:
    """One account plus helpers to import fills and read the resulting state."""

    def __init__(self, session: AsyncSession, broker: BrokerType, seed: Any) -> None:
        self.session = session
        self.broker = broker
        self.user, self.portfolio, self.account, self.playbook, self.taxonomy, _ = seed

    async def run_import(self, *fills: _Fill, overwrite: bool = False) -> Any:
        content, filename = _content(self.broker, fills)
        result = await ImportService(self.session).import_trades(
            content=content,
            filename=filename,
            broker=self.broker,
            portfolio_id=self.portfolio.id,
            account_id=self.account.id,
            user_id=self.user.id,
            overwrite_manually_edited=overwrite,
        )
        await self.session.flush()
        self.session.expire_all()
        await self.session.refresh(self.user)
        await self.session.refresh(self.portfolio)
        await self.session.refresh(self.account)
        await self.session.refresh(self.playbook)
        await self.session.refresh(self.taxonomy)
        return result

    async def trades(self, symbol: str = "AAPL") -> list[Trade]:
        stmt = (
            select(Trade)
            .where(Trade.account_id == self.account.id, Trade.symbol == symbol)
            .order_by(Trade.opened_at, Trade.closed_at.asc().nulls_last(), Trade.quantity.desc(), Trade.id)
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def legs(self, trade_id: uuid.UUID) -> list[LogicalExecution]:
        stmt = (
            select(LogicalExecution).where(LogicalExecution.trade_id == trade_id, LogicalExecution.deleted.is_(False)).execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def _state_of(self, trade: Trade) -> _State:
        opening = closing = Decimal("0")
        for leg in await self.legs(trade.id):
            # Flip executions carry no open/close marker; their direction tells the role.
            is_opening = leg.open_close == "O" if leg.open_close in ("O", "C") else Direction(leg.direction) == Direction(trade.direction)
            if is_opening:
                opening += leg.quantity
            else:
                closing += leg.quantity
        # A commission divided by three is stored with eight decimals.
        net_pnl = None if trade.net_pnl is None else round(trade.net_pnl, 6)
        return _State("open" if trade.closed_at is None else "closed", trade.quantity, trade.pnl, net_pnl, opening, closing)

    async def state(self, symbol: str = "AAPL") -> list[_State]:
        """Return the state of all trades after checking that no execution is unlinked."""
        stmt = (
            select(func.count())
            .select_from(LogicalExecution)
            .where(LogicalExecution.account_id == self.account.id, LogicalExecution.trade_id.is_(None), LogicalExecution.deleted.is_(False))
        )
        assert (await self.session.execute(stmt)).scalar_one() == 0, "execution without a trade"
        return [await self._state_of(trade) for trade in await self.trades(symbol)]

    async def live_executions(self) -> int:
        stmt = (
            select(func.count())
            .select_from(LogicalExecution)
            .where(LogicalExecution.account_id == self.account.id, LogicalExecution.symbol != "MSFT", LogicalExecution.deleted.is_(False))
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def document(self, trade: Trade, journal: str = "documented") -> None:
        """Document one trade only, without propagation to open siblings."""
        trade.journal = journal
        trade.is_manually_edited = True
        await self.session.flush()

    async def update(self, trade: Trade, **fields: Any) -> None:
        """Document a trade the way the API does, including propagation."""
        await TradeService(self.session).update_trade(trade.id, TradeUpdate(**fields), self.user.id)
        await self.session.flush()


async def _world(session: AsyncSession, broker: BrokerType = BrokerType.IBKR) -> _World:
    seed = await _seed(session)
    account = seed[2]
    if broker == BrokerType.SCHWAB:
        account.type = AccountType.SCHWAB
        account.account_number = _SCHWAB_ACCOUNT
    elif broker == BrokerType.GENERIC:
        account.type = AccountType.GENERIC
    await session.flush()
    return _World(session, broker, seed)


def _other(number: int) -> _Fill:
    """Return an unrelated purchase whose only purpose is to trigger a rebuild."""
    return _Fill(100 + number, f"{10 + number}", 10, "400.0", symbol="MSFT", conid=272093)


_BUY_50_A = _Fill(1, "01", 50, "100.0")
_BUY_50_B = _Fill(2, "02", 50, "102.0")
_SELL_100 = _Fill(3, "05", -100, "110.0", "C", "900")
_BUY_100 = _Fill(4, "01", 100, "100.0")
_SELL_50_A = _Fill(5, "05", -50, "110.0", "C", "500")
_SELL_50_B = _Fill(6, "06", -50, "112.0", "C", "600")
_SELL_25_A = _Fill(7, "06", -25, "112.0", "C", "300")
_SELL_25_B = _Fill(8, "07", -25, "114.0", "C", "350")

_SHARED_FLOWS = {
    "shared_sale": ((_BUY_50_A, _BUY_50_B, _SELL_100), [_closed("50", "500", "498.5"), _closed("50", "400", "398.5")]),
    "shared_purchase": ((_BUY_100, _SELL_50_A, _SELL_50_B), [_closed("50", "500", "498.5"), _closed("50", "600", "598.5")]),
}


# ─── Shared executions ────────────────────────────────────────────────────────


@pytest.mark.parametrize("broker", [BrokerType.IBKR, BrokerType.GENERIC, BrokerType.SCHWAB])
@pytest.mark.parametrize("flow", list(_SHARED_FLOWS))
@pytest.mark.parametrize("documented", [(), (0,), (1,), (0, 1)])
async def test_shared_execution_keeps_all_legs(db_session: AsyncSession, broker: BrokerType, flow: str, documented: tuple[int, ...]) -> None:
    world = await _world(db_session, broker)
    fills, expected = _SHARED_FLOWS[flow]
    await world.run_import(*fills)
    assert await world.state() == expected

    trades = await world.trades()
    documented_ids = {trades[index].id for index in documented}
    for index in documented:
        await world.document(trades[index])

    for count in (1, 2):
        await world.run_import(*fills, *[_other(n) for n in range(1, count + 1)])
        assert await world.state() == expected
        assert {trade.id for trade in await world.trades() if trade.is_manually_edited} == documented_ids


async def test_open_part_documented_keeps_closed_sibling_and_closes_later(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    await world.run_import(_BUY_100, _SELL_50_A)
    closed, still_open = await world.trades()
    await world.document(still_open)

    await world.run_import(_BUY_100, _SELL_50_A, _other(1))
    assert await world.state() == [_closed("50", "500", "498.5"), _open("50")]

    await world.run_import(_BUY_100, _SELL_50_A, _other(1), _SELL_50_B)
    assert await world.state() == [_closed("50", "500", "498.5"), _closed("50", "600", "598.5")]
    assert [trade.journal for trade in await world.trades()] == [None, "documented"]


async def test_second_sale_in_later_import_creates_complete_sibling(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    await world.run_import(_BUY_100, _SELL_50_A)
    closed = (await world.trades())[0]
    await world.document(closed)

    result = await world.run_import(_BUY_100, _SELL_50_A, _SELL_50_B)

    assert await world.state() == [_closed("50", "500", "498.5"), _closed("50", "600", "598.5")]
    assert (await world.trades())[0].id == closed.id
    assert result.warnings == []


@pytest.mark.parametrize("documented", [0, 1])
async def test_execution_split_over_several_levels(db_session: AsyncSession, documented: int) -> None:
    """Documentation through the service also reaches the open sibling."""
    world = await _world(db_session)
    await world.run_import(_BUY_100, _SELL_50_A)
    await world.update((await world.trades())[documented], journal="plan")

    fills = [_BUY_100, _SELL_50_A]
    for extra in (_other(1), _SELL_25_A, _other(2), _SELL_25_B, _other(3)):
        fills.append(extra)
        await world.run_import(*fills)
        states = await world.state()
        assert sum(state.quantity for state in states) == Decimal("100")

    assert states == [_closed("50", "500", "498.5"), _closed("25", "300", "298.75"), _closed("25", "350", "348.75")]


# ─── Partial sale of an open documented trade ─────────────────────────────────


async def _document_fully(world: _World, trade: Trade) -> None:
    await world.update(trade, journal="plan", user_rating=4, playbook_id=world.playbook.id, taxonomy_ids=[world.taxonomy.id])


async def _documentation(world: _World) -> list[tuple[str | None, int | None, bool, list[uuid.UUID], bool]]:
    rows = []
    for trade in await world.trades():
        tags = list((await world.session.execute(select(TradeTaxonomy.taxonomy_id).where(TradeTaxonomy.trade_id == trade.id))).scalars())
        rows.append((trade.journal, trade.user_rating, trade.playbook_id == world.playbook.id, tags, trade.is_manually_edited))
    return rows


async def test_partial_sale_keeps_rest_open_and_inherits_documentation(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    full = ("plan", 4, True, [world.taxonomy.id], True)
    await world.run_import(_BUY_100)
    original = (await world.trades())[0]
    await _document_fully(world, original)

    result = await world.run_import(_BUY_100, _SELL_50_A)
    assert await world.state() == [_closed("50", "500", "498.5"), _open("50")]
    assert await _documentation(world) == [full, full]
    assert (await world.trades())[0].id == original.id
    assert result.trades_protected_skipped == 0

    await world.run_import(_BUY_100, _SELL_50_A, _SELL_25_A)
    await world.run_import(_BUY_100, _SELL_50_A, _SELL_25_A, _SELL_25_B)
    await world.run_import(_BUY_100, _SELL_50_A, _SELL_25_A, _SELL_25_B, _other(1))
    assert await world.state() == [_closed("50", "500", "498.5"), _closed("25", "300", "298.75"), _closed("25", "350", "348.75")]
    assert await _documentation(world) == [full, full, full]


async def test_several_partial_sales_in_one_import_inherit_documentation(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    full = ("plan", 4, True, [world.taxonomy.id], True)
    await world.run_import(_BUY_100)
    await _document_fully(world, (await world.trades())[0])
    sales = (_Fill(20, "05", -30, "110.0", "C", "300"), _Fill(21, "06", -20, "112.0", "C", "240"))

    for fills in ((_BUY_100, *sales), (_BUY_100, *sales, _other(1))):
        await world.run_import(*fills)
        assert await world.state() == [_closed("30", "300", "298.7"), _closed("20", "240", "238.8"), _open("50")]
        assert await _documentation(world) == [full, full, full]


async def test_later_import_keeps_changed_documentation_of_the_rest(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    await world.run_import(_BUY_100)
    await _document_fully(world, (await world.trades())[0])
    await world.run_import(_BUY_100, _SELL_50_A)
    await world.update((await world.trades())[1], journal="own text")

    await world.run_import(_BUY_100, _SELL_50_A, _other(1))

    assert [trade.journal for trade in await world.trades()] == ["plan", "own text"]


async def test_undocumented_partial_sale_does_not_mark_the_rest(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    await world.run_import(_BUY_100)
    await world.run_import(_BUY_100, _SELL_50_A)
    assert await world.state() == [_closed("50", "500", "498.5"), _open("50")]
    assert not any(trade.is_manually_edited for trade in await world.trades())


# ─── Spreads ──────────────────────────────────────────────────────────────────


def _spreads(count: int) -> list[_Fill]:
    fills = []
    for number in range(1, count + 1):
        fills.append(_Fill(30 + number, f"0{number}", -1, "5.0", symbol="SPY", conid=1, order=f"o{number}", strike=500))
        fills.append(_Fill(40 + number, f"0{number}", 1, "3.0", symbol="SPY", conid=2, order=f"o{number}", strike=495))
    fills.append(_Fill(50, "05", count, "2.0", "C", str(300 * count), symbol="SPY", conid=1, order="c1", strike=500))
    fills.append(_Fill(51, "05", -count, "1.0", "C", str(-200 * count), symbol="SPY", conid=2, order="c1", strike=495))
    return fills


@pytest.mark.parametrize(("count", "documented"), [(2, 0), (2, 1), (2, 2), (3, 0), (3, 1), (3, 2), (3, 3)])
async def test_spreads_closed_by_one_order_do_not_fragment(db_session: AsyncSession, count: int, documented: int) -> None:
    world = await _world(db_session)
    fills = _spreads(count)
    await world.run_import(*fills)
    before = await world.state("SPY")
    executions = await world.live_executions()
    assert len(before) == count
    assert all((s.status, s.pnl, s.opening, s.closing) == ("closed", Decimal("100"), Decimal("2"), Decimal("2")) for s in before)
    for trade in (await world.trades("SPY"))[:documented]:
        await world.document(trade)

    for later in range(1, 5):
        await world.run_import(*fills, *[_other(n) for n in range(1, later + 1)])
        assert await world.state("SPY") == before
        assert all(trade.is_combo for trade in await world.trades("SPY"))
        assert await world.live_executions() == executions


# ─── Flips and identical timestamps ───────────────────────────────────────────

_FLIP = _Fill(10, "05", -100, "110.0", "C;O", "500")
_COVER = _Fill(11, "06", 50, "105.0", "C", "250")


@pytest.mark.parametrize("broker", [BrokerType.IBKR, BrokerType.GENERIC])
@pytest.mark.parametrize("covered", [False, True])
@pytest.mark.parametrize("documented", [0, 1])
async def test_position_flip_keeps_both_trades(db_session: AsyncSession, broker: BrokerType, covered: bool, documented: int) -> None:
    world = await _world(db_session, broker)
    fills = (_BUY_50_A, _FLIP, _COVER) if covered else (_BUY_50_A, _FLIP)
    await world.run_import(*fills)
    before = await world.state()
    assert [(s.status, s.opening, s.closing) for s in before] == [
        ("closed", Decimal("50"), Decimal("50")),
        ("closed" if covered else "open", Decimal("50"), Decimal("50") if covered else Decimal("0")),
    ]
    await world.document((await world.trades())[documented])

    for count in (1, 2):
        await world.run_import(*fills, *[_other(n) for n in range(1, count + 1)])
        assert await world.state() == before


@pytest.mark.parametrize("documented", [0, 1, 2])
async def test_flip_that_closes_two_trades(db_session: AsyncSession, documented: int) -> None:
    world = await _world(db_session)
    fills = (_BUY_50_A, _BUY_50_B, _Fill(12, "05", -150, "110.0", "C;O", "900"))
    await world.run_import(*fills)
    before = await world.state()
    assert [(s.status, s.quantity) for s in before] == [("closed", Decimal("50")), ("closed", Decimal("50")), ("open", Decimal("50"))]
    await world.document((await world.trades())[documented])

    for count in (1, 2):
        await world.run_import(*fills, *[_other(n) for n in range(1, count + 1)])
        assert await world.state() == before


@pytest.mark.parametrize("documented", [0, 1])
async def test_purchase_and_sales_in_the_same_second(db_session: AsyncSession, documented: int) -> None:
    world = await _world(db_session)
    fills = (_Fill(1, "05", 100, "100.0"), _Fill(2, "05", -50, "110.0", "C", "500"), _Fill(3, "05", -50, "112.0", "C", "600"))
    await world.run_import(*fills)
    before = sorted(await world.state())
    assert before == [_closed("50", "500", "498.5"), _closed("50", "600", "598.5")]
    await world.document((await world.trades())[documented])

    for count in (1, 2):
        await world.run_import(*fills, *[_other(n) for n in range(1, count + 1)])
        assert sorted(await world.state()) == before


# ─── Overwrite, late data, removed documentation ──────────────────────────────


@pytest.mark.parametrize("flow", list(_SHARED_FLOWS))
@pytest.mark.parametrize("documented", [(0,), (1,), (0, 1)])
async def test_overwrite_import_keeps_shares(db_session: AsyncSession, flow: str, documented: tuple[int, ...]) -> None:
    world = await _world(db_session)
    fills, expected = _SHARED_FLOWS[flow]
    await world.run_import(*fills)
    trades = await world.trades()
    for index in documented:
        await world.document(trades[index])

    await world.run_import(*fills, _other(1), overwrite=True)
    assert await world.state() == expected
    await world.run_import(*fills, _other(1), _other(2))
    assert await world.state() == expected


async def test_edited_sibling_share_survives_import_and_is_reset_by_overwrite(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    fills, expected = _SHARED_FLOWS["shared_sale"]
    await world.run_import(*fills)
    first, second = await world.trades()
    await world.document(first)
    edited = next(leg for leg in await world.legs(second.id) if leg.open_close == "C")
    edited.user_modified = True
    edited_id = edited.id
    await world.session.flush()

    await world.run_import(*fills, _other(1))
    # The edited row never carried a P&L, so only legs and status are compared.
    assert [(s.status, s.opening, s.closing) for s in await world.state()] == [(s.status, s.opening, s.closing) for s in expected]
    assert await world.session.get(LogicalExecution, edited_id) is not None

    await world.run_import(*fills, _other(1), overwrite=True)
    assert await world.state() == expected
    assert await world.session.get(LogicalExecution, edited_id) is None


async def test_older_purchase_imported_later_keeps_documented_trade(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    fills, _ = _SHARED_FLOWS["shared_purchase"]
    await world.run_import(*fills)
    documented = (await world.trades())[0]
    documented_id = documented.id
    await world.document(documented)
    older = _Fill(9, "01", 20, "90.0", time="080000")

    await world.run_import(older, *fills)
    after = await world.state()
    executions = await world.live_executions()
    assert sum(state.opening for state in after) == Decimal("120")
    assert sum(state.closing for state in after) == Decimal("100")
    assert all(state.opening == state.quantity for state in after)
    kept = next(trade for trade in await world.trades() if trade.id == documented_id)
    assert (kept.quantity, kept.pnl, kept.net_pnl) == (Decimal("50"), Decimal("500"), Decimal("498.5"))

    await world.run_import(older, *fills, _other(1))
    assert await world.state() == after
    assert await world.live_executions() == executions


async def test_removed_documentation_restores_normal_rebuild(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    fills, expected = _SHARED_FLOWS["shared_purchase"]
    await world.run_import(*fills)
    await world.document((await world.trades())[0])
    await world.run_import(*fills, _other(1))
    trade = (await world.trades())[0]
    trade.journal = None
    trade.is_manually_edited = False
    await world.session.flush()

    await world.run_import(*fills, _other(1), _other(2))
    assert await world.state() == expected


async def test_deleted_documented_trade_is_rebuilt(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    fills, expected = _SHARED_FLOWS["shared_purchase"]
    await world.run_import(*fills)
    documented = (await world.trades())[0]
    await world.document(documented)
    await world.session.delete(documented)
    await world.session.flush()

    await world.run_import(*fills, _other(1))
    assert await world.state() == expected


# ─── Repository contract ──────────────────────────────────────────────────────


async def test_consolidate_merges_undocumented_shares_into_one_remainder(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    fills = (_BUY_50_A, _BUY_50_B, _Fill(12, "03", 50, "104.0"), _Fill(13, "05", -150, "110.0", "C", "1200"))
    await world.run_import(*fills)
    first = (await world.trades())[0]
    share = next(leg for leg in await world.legs(first.id) if leg.open_close == "C")
    root_id = share.parent_id

    families = await ExecutionRepository(db_session).consolidate_protected_split_families(world.user.id, world.account.id, {first.id})

    assert families.holder_trade_ids == {first.id}
    assert root_id is not None
    remainder_id = next(iter(families.retained_ids - {share.id, root_id}))
    assert families.retained_ids == {share.id, root_id, remainder_id}
    assert {root.execution_id for root in families.root_by_execution_id.values()} == {root_id}
    remainder = await db_session.get(LogicalExecution, remainder_id, populate_existing=True)
    assert remainder is not None
    assert (remainder.quantity, remainder.pnl, remainder.trade_id, remainder.parent_id) == (Decimal("100"), Decimal("800"), None, root_id)
    assert round(remainder.commission + share.commission, 6) == Decimal("1")
    siblings = await db_session.execute(select(LogicalExecution.id).where(LogicalExecution.parent_id == root_id))
    assert set(siblings.scalars()) == {share.id, remainder_id}


async def test_consolidate_ignores_families_without_documented_trade(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    fills, expected = _SHARED_FLOWS["shared_sale"]
    await world.run_import(*fills)
    repo = ExecutionRepository(db_session)

    assert await repo.consolidate_protected_split_families(world.user.id, world.account.id, set()) == ProtectedSplitFamilies()
    assert await repo.consolidate_protected_split_families(world.user.id, world.account.id, {uuid.uuid4()}) == ProtectedSplitFamilies()
    assert await world.state() == expected


# ─── Unusual documented trades ────────────────────────────────────────────────


async def test_share_with_higher_commission_than_reported_does_not_break_import(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    fills = (_BUY_50_A, _BUY_50_B, _SELL_100)
    await world.run_import(*fills)
    documented = (await world.trades())[0]
    await world.document(documented)
    share = next(leg for leg in await world.legs(documented.id) if leg.open_close == "C")
    share.commission, share.user_modified = Decimal("1.5"), True
    await db_session.flush()

    for overwrite in (False, True):
        await world.run_import(*fills, _other(1), overwrite=overwrite)
        assert await world.state() == [_closed("50", "500", "498.5"), _closed("50", "400", "399")]


@pytest.mark.parametrize("last_sales", [(60,), (25, 35)])
async def test_documented_trade_of_the_same_second_leaves_siblings_alone(db_session: AsyncSession, last_sales: tuple[int, ...]) -> None:
    """A closed documented trade with the same opening time does not absorb a rebuilt one."""
    world = await _world(db_session)
    fills = [
        _Fill(60, "01", 50, "100.0"),
        _Fill(61, "01", 100, "100.0"),
        _Fill(62, "02", -50, "110.0", "C", "500"),
        _Fill(63, "03", -40, "110.0", "C", "400"),
        *(_Fill(64 + index, f"0{4 + index}", -size, "110.0", "C", str(size * 10)) for index, size in enumerate(last_sales)),
    ]
    await world.run_import(*fills)
    before = await world.state()
    assert [state.quantity for state in before] == [50, 40, *last_sales]
    for trade in (await world.trades())[:2]:
        await world.document(trade)

    for later in (1, 2):
        await world.run_import(*fills, *[_other(n) for n in range(1, later + 1)])
        assert await world.state() == before


@pytest.mark.parametrize("second_day", ["01", "02"], ids=["same_second", "next_day"])
async def test_partial_sale_of_merged_trade_gives_the_rest_its_execution(db_session: AsyncSession, second_day: str) -> None:
    world = await _world(db_session)
    fills = [_Fill(70, "01", 50, "100.0"), _Fill(71, second_day, 50, "100.0")]
    await world.run_import(*fills)
    merged = await TradeService(db_session).merge_trades([trade.id for trade in await world.trades()], world.user.id)
    db_session.expire_all()
    for row in (world.user, world.portfolio, world.account):
        await db_session.refresh(row)
    await world.document((await world.trades())[0])

    fills.append(_Fill(72, "05", -50, "110.0", "C", "500"))
    await world.run_import(*fills)
    assert await world.state() == [_closed("50", "500", "498"), _open("50")]
    assert merged.id in {trade.id for trade in await world.trades()}
    assert [trade.journal for trade in await world.trades()] == ["documented", "documented"]

    await world.run_import(*fills, _Fill(73, "06", -50, "112.0", "C", "600"))
    assert await world.state() == [_closed("50", "500", "498"), _closed("50", "600", "598")]


@pytest.mark.parametrize("last_sales", [(60,), (25, 35)])
async def test_open_documented_trade_of_the_same_second_is_not_overwritten(db_session: AsyncSession, last_sales: tuple[int, ...]) -> None:
    world = await _world(db_session)
    fills = [
        _Fill(80, "01", 100, "100.0"),
        _Fill(81, "01", 50, "100.0"),
        _Fill(82, "02", -40, "110.0", "C", "400"),
        *(_Fill(83 + index, f"0{3 + index}", -size, "110.0", "C", str(size * 10)) for index, size in enumerate(last_sales)),
    ]
    await world.run_import(*fills)
    before = await world.state()
    trades = await world.trades()
    assert [state.quantity for state in before] == [40, *last_sales, 50]
    await world.document(trades[0], "closed")
    await world.document(trades[-1], "open")
    documented_ids = (trades[0].id, trades[-1].id)

    for later in (1, 2):
        await world.run_import(*fills, *[_other(n) for n in range(1, later + 1)])
        assert await world.state() == before
        trades = await world.trades()
        assert [trade.journal for trade in trades] == ["closed", *[None] * len(last_sales), "open"]
        assert (trades[0].id, trades[-1].id) == documented_ids


async def test_rest_of_merged_trade_does_not_replace_trade_of_the_same_second(db_session: AsyncSession) -> None:
    world = await _world(db_session)
    fills = [_Fill(90, "01", 100, "100.0"), _Fill(91, "02", 50, "100.0"), _Fill(92, "02", 50, "101.0")]
    await world.run_import(*fills)
    trades = await world.trades()
    first_id = trades[0].id
    second = next(trade for trade in trades[1:] if trade.entry_price == 100)
    other_id = next(trade.id for trade in trades[1:] if trade.entry_price == 101)
    await TradeService(db_session).merge_trades([first_id, second.id], world.user.id)
    db_session.expire_all()
    for row in (world.user, world.portfolio, world.account):
        await db_session.refresh(row)
    await world.document(next(trade for trade in await world.trades() if trade.id == first_id), "plan")

    await world.run_import(*fills, _Fill(93, "05", -100, "110.0", "C", "1000"))

    by_price = {(trade.opened_at.day, int(trade.entry_price or 0)): trade for trade in await world.trades()}
    assert {key: trade.journal for key, trade in by_price.items()} == {(1, 100): "plan", (2, 100): "plan", (2, 101): None}
    assert by_price[(2, 101)].id == other_id
    assert await world.state() == [_closed("100", "1000", "998"), _open("50"), _open("50")]
