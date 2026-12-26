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
"""Tests for the session filter behind the account limit of a token."""

import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, joinedload, selectinload

from app.core.account_limit import account_limit_lifted, limited_to_accounts
from app.models.account import Account
from app.models.broker_import_run import BrokerImportRun
from app.models.logical_execution import EXECUTION_ORIGIN_MANUAL, LogicalExecution
from app.models.portfolio import Portfolio
from app.models.trade import AssetClass, Direction, Trade
from app.models.trade_note import TradeNote
from app.models.user import User

pytestmark = pytest.mark.integration

_MODELS: list[Any] = [Trade, LogicalExecution, Account, BrokerImportRun, TradeNote]


@dataclass
class _Data:
    session: AsyncSession
    user_id: uuid.UUID
    allowed: uuid.UUID
    allowed_trade: uuid.UUID
    other_trade: uuid.UUID


@pytest_asyncio.fixture()
async def data(db_session: AsyncSession) -> AsyncGenerator[_Data]:
    """One row of each model in an allowed account, in another one, and trade and leg without an account.

    The allowed trade also has a leg that belongs to the other account.
    """
    session = db_session
    suffix = uuid.uuid4().hex[:8]
    user = User(username=f"limit_{suffix}", email=f"limit_{suffix}@example.com", hashed_password="not-used-in-test")
    session.add(user)
    await session.flush()
    portfolio = Portfolio(user_id=user.id, name="Limit", base_currency="USD")
    session.add(portfolio)
    await session.flush()
    accounts = [Account(user_id=user.id, portfolio_id=portfolio.id, name=name, currency="USD") for name in ("allowed", "other")]
    session.add_all(accounts)
    await session.flush()
    trades = []
    for account_id in (accounts[0].id, accounts[1].id, None):
        trade = Trade(
            user_id=user.id,
            account_id=account_id,
            symbol="AAPL",
            direction=Direction.LONG,
            asset_class=AssetClass.EQUITY,
            quantity=Decimal(1),
            entry_price=Decimal(100),
            opened_at=datetime(2026, 6, 1, tzinfo=UTC),
        )
        session.add(trade)
        await session.flush()
        trades.append(trade.id)
        session.add(TradeNote(trade_id=trade.id, user_id=user.id, content="note"))
        session.add(_leg(user.id, account_id, trade.id))
        if account_id is not None:
            session.add(BrokerImportRun(account_id=account_id, user_id=user.id, trigger="manual", status="success"))
    session.add(_leg(user.id, accounts[1].id, trades[0]))
    await session.commit()
    allowed = accounts[0].id
    session.expunge_all()
    yield _Data(session, user.id, allowed, trades[0], trades[1])


def _leg(user_id: uuid.UUID, account_id: uuid.UUID | None, trade_id: uuid.UUID) -> LogicalExecution:
    return LogicalExecution(
        user_id=user_id,
        account_id=account_id,
        trade_id=trade_id,
        origin=EXECUTION_ORIGIN_MANUAL,
        symbol="AAPL",
        direction=Direction.LONG,
        asset_class=AssetClass.EQUITY,
        quantity=Decimal(1),
        price=Decimal(100),
        executed_at=datetime(2026, 6, 1, tzinfo=UTC),
        open_close="O",
    )


async def _count(data: _Data, model: Any) -> int:
    return int((await data.session.execute(select(func.count()).select_from(model).where(model.user_id == data.user_id))).scalar_one())


@pytest.mark.parametrize("model", _MODELS, ids=lambda model: model.__name__)
async def test_every_kind_of_select_is_limited(data: _Data, model: Any) -> None:
    unlimited = await _count(data, model)
    other = aliased(model)
    with limited_to_accounts(data.session, [data.allowed]):
        assert await _count(data, model) == 1
        assert len((await data.session.execute(select(model.id).where(model.user_id == data.user_id))).all()) == 1
        (row,) = (await data.session.execute(select(model).where(model.user_id == data.user_id))).scalars()
        assert len((await data.session.execute(select(other).where(other.user_id == data.user_id))).all()) == 1
        subquery = select(model.id).where(model.user_id == data.user_id).subquery()
        assert (await data.session.execute(select(func.count()).select_from(subquery))).scalar_one() == 1
        with account_limit_lifted(data.session):
            assert await _count(data, model) == unlimited > 1
        assert await _count(data, model) == 1
    assert await _count(data, model) == unlimited
    assert row.user_id == data.user_id


@pytest.mark.parametrize("model", _MODELS, ids=lambda model: model.__name__)
async def test_bulk_update_and_delete_are_limited(data: _Data, model: Any) -> None:
    unlimited = await _count(data, model)
    # Children of the allowed account would block its deletion or go with it, so accounts are only updated.
    with limited_to_accounts(data.session, [data.allowed]):
        updated = await data.session.execute(update(model).where(model.user_id == data.user_id).values(user_id=data.user_id).returning(model.id))
        assert len(updated.all()) == 1
        if model is not Account:
            deleted = await data.session.execute(delete(model).where(model.user_id == data.user_id).returning(model.id))
            assert len(deleted.all()) == 1
            assert await _count(data, model) == 0
    if model is not Account:
        assert await _count(data, model) == unlimited - 1


async def test_get_and_joins_are_limited(data: _Data) -> None:
    with limited_to_accounts(data.session, [data.allowed]):
        assert await data.session.get(Trade, data.other_trade) is None
        assert await data.session.get(Trade, data.allowed_trade) is not None
        joined = select(TradeNote.id).join(Trade, Trade.id == TradeNote.trade_id).where(Trade.user_id == data.user_id)
        assert len((await data.session.execute(joined)).all()) == 1
        legs = select(LogicalExecution.id).join(Trade, Trade.id == LogicalExecution.trade_id).where(Trade.user_id == data.user_id)
        assert len((await data.session.execute(legs)).all()) == 1


@pytest.mark.parametrize("loading", [selectinload, joinedload, None])
async def test_loaded_relationships_are_limited_only_while_the_limit_applies(data: _Data, loading: Any) -> None:
    """The allowed trade has a second leg in the other account."""
    query = select(Trade).where(Trade.id == data.allowed_trade).execution_options(populate_existing=True)
    if loading is not None:
        query = query.options(loading(Trade.logical_executions))

    async def loaded_legs() -> int:
        trade = (await data.session.execute(query)).unique().scalar_one()
        if loading is None:
            await data.session.refresh(trade, ["logical_executions"])
        return len(trade.logical_executions)

    with limited_to_accounts(data.session, [data.allowed]):
        assert await loaded_legs() == 1
        with account_limit_lifted(data.session):
            data.session.expunge_all()
            assert await loaded_legs() == 2
        # Loaded without the limit, but the relationship is loaded again with it.
        trade = await data.session.get_one(Trade, data.allowed_trade)
        await data.session.refresh(trade, ["logical_executions"])
        assert len(trade.logical_executions) == 1


async def test_no_limit_and_empty_list(data: _Data) -> None:
    unlimited = await _count(data, Trade)
    with limited_to_accounts(data.session, None), account_limit_lifted(data.session):
        assert await _count(data, Trade) == unlimited
    with limited_to_accounts(data.session, []):
        assert await _count(data, Trade) == 0


async def test_limit_ends_with_an_error(data: _Data) -> None:
    unlimited = await _count(data, Trade)
    with pytest.raises(RuntimeError), limited_to_accounts(data.session, [data.allowed]), account_limit_lifted(data.session):
        raise RuntimeError
    assert await _count(data, Trade) == unlimited
