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

"""Integration tests verifying account row locking across concurrent imports."""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.account import Account, AccountType
from app.models.broker_raw_transaction import BrokerRawTransaction
from app.models.logical_execution import LogicalExecution
from app.models.portfolio import Portfolio
from app.models.trade import Trade
from app.models.user import User
from app.repositories.portfolio_repository import PortfolioRepository
from app.services.brokers.contracts import BrokerType
from app.services.import_service import ImportService

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

_XML_A = b"""<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="LockTestA" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U1111111" fromDate="20260101" toDate="20261231" period="Annual">
      <Trades>
        <Trade accountId="U1111111" assetCategory="STK" symbol="AAPL" conid="265598"
               tradeDate="20260601" dateTime="20260601;093000"
               quantity="10" tradePrice="100.00" ibCommission="-1.00"
               fifoPnlRealized="0" openCloseIndicator="O"
               buySell="BUY" transactionID="9000001" multiplier="1" currency="USD" />
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>
"""

_XML_B = b"""<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="LockTestB" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U1111111" fromDate="20260101" toDate="20261231" period="Annual">
      <Trades>
        <Trade accountId="U1111111" assetCategory="STK" symbol="MSFT" conid="272093"
               tradeDate="20260602" dateTime="20260602;103000"
               quantity="5" tradePrice="400.00" ibCommission="-1.00"
               fifoPnlRealized="0" openCloseIndicator="O"
               buySell="BUY" transactionID="9000002" multiplier="1" currency="USD" />
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>
"""


async def _set_rls(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(text(f"SET LOCAL app.current_user_id = '{user_id}'"))  # noqa: S608


async def _seed_user_account(
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    suffix = uuid.uuid4().hex[:8]
    async with session_factory() as session:
        user = User(
            username=f"lock_{suffix}",
            email=f"lock_{suffix}@example.com",
            hashed_password="not-used-in-test",
        )
        session.add(user)
        await session.flush()
        await _set_rls(session, user.id)
        portfolio = Portfolio(user_id=user.id, name="Lock Portfolio", base_currency="USD")
        session.add(portfolio)
        await session.flush()
        account = Account(
            user_id=user.id,
            portfolio_id=portfolio.id,
            name="Lock IBKR",
            type=AccountType.IBKR,
            currency="USD",
        )
        session.add(account)
        await session.commit()
        return user.id, portfolio.id, account.id


async def _cleanup_user(session_factory: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> None:
    async with session_factory() as session:
        await _set_rls(session, user_id)
        await session.execute(delete(LogicalExecution).where(LogicalExecution.user_id == user_id))
        await session.execute(delete(BrokerRawTransaction).where(BrokerRawTransaction.user_id == user_id))
        await session.execute(delete(Trade).where(Trade.user_id == user_id))
        await session.execute(delete(Account).where(Account.user_id == user_id))
        await session.execute(delete(Portfolio).where(Portfolio.user_id == user_id))
        await session.execute(delete(User).where(User.id == user_id))
        await session.commit()


async def test_concurrent_imports_serialize_without_duplicates(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id, account_id = await _seed_user_account(session_factory)

    import_a_locked = asyncio.Event()
    release_import_a = asyncio.Event()
    import_b_done = asyncio.Event()
    first_call_paused = False
    orig_get_portfolio = PortfolioRepository.get_by_id

    async def _pausing_get_portfolio(self: PortfolioRepository, pid: uuid.UUID, uid: uuid.UUID) -> Portfolio | None:
        nonlocal first_call_paused
        if not first_call_paused:
            first_call_paused = True
            import_a_locked.set()
            await release_import_a.wait()
        return await orig_get_portfolio(self, pid, uid)

    try:

        async def _run_import() -> object:
            async with session_factory() as session:
                await _set_rls(session, user_id)
                result = await ImportService(session).import_trades(
                    content=_XML_A,
                    filename="a.xml",
                    broker=BrokerType.IBKR,
                    portfolio_id=portfolio_id,
                    account_id=account_id,
                    user_id=user_id,
                )
                await session.commit()
                return result

        async def _run_import_b() -> object:
            res = await _run_import()
            import_b_done.set()
            return res

        with patch.object(PortfolioRepository, "get_by_id", _pausing_get_portfolio):
            task_a = asyncio.create_task(_run_import())
            await asyncio.wait_for(import_a_locked.wait(), timeout=5.0)
            task_b = asyncio.create_task(_run_import_b())

            # Import B must wait on the account FOR UPDATE lock while A holds it.
            await asyncio.sleep(0.2)
            assert not import_b_done.is_set()

            release_import_a.set()
            res_a, res_b = await asyncio.gather(task_a, task_b)

        assert res_a.raw_transactions_created == 1  # type: ignore[attr-defined]
        assert res_a.trades_created == 1  # type: ignore[attr-defined]
        assert res_b.raw_transactions_created == 0  # type: ignore[attr-defined]
        assert res_b.trades_created == 0  # type: ignore[attr-defined]

        async with session_factory() as session:
            await _set_rls(session, user_id)
            raw_count = await session.scalar(select(func.count()).select_from(BrokerRawTransaction).where(BrokerRawTransaction.account_id == account_id))
            exec_count = await session.scalar(select(func.count()).select_from(LogicalExecution).where(LogicalExecution.account_id == account_id))
            trade_count = await session.scalar(select(func.count()).select_from(Trade).where(Trade.account_id == account_id))
        assert raw_count == 1
        assert exec_count == 1
        assert trade_count == 1
    finally:
        release_import_a.set()
        await _cleanup_user(session_factory, user_id)


async def test_fresh_start_waits_for_running_import(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id, account_id = await _seed_user_account(session_factory)

    import_a_locked = asyncio.Event()
    release_import_a = asyncio.Event()
    fresh_start_done = asyncio.Event()
    first_call_paused = False
    order: list[str] = []
    orig_get_portfolio = PortfolioRepository.get_by_id

    async def _pausing_get_portfolio(self: PortfolioRepository, pid: uuid.UUID, uid: uuid.UUID) -> Portfolio | None:
        nonlocal first_call_paused
        if not first_call_paused:
            first_call_paused = True
            import_a_locked.set()
            await release_import_a.wait()
        return await orig_get_portfolio(self, pid, uid)

    try:

        async def _run_import_a() -> None:
            async with session_factory() as session:
                await _set_rls(session, user_id)
                await ImportService(session).import_trades(
                    content=_XML_A,
                    filename="a.xml",
                    broker=BrokerType.IBKR,
                    portfolio_id=portfolio_id,
                    account_id=account_id,
                    user_id=user_id,
                )
                await session.commit()
                order.append("import_a_committed")

        async def _run_fresh_start() -> object:
            async with session_factory() as session:
                await _set_rls(session, user_id)
                res = await ImportService(session).fresh_start_import(
                    content=_XML_B,
                    filename="b.xml",
                    broker=BrokerType.IBKR,
                    portfolio_id=portfolio_id,
                    account_id=account_id,
                    user_id=user_id,
                )
                await session.commit()
                order.append("fresh_start_committed")
                fresh_start_done.set()
                return res

        with patch.object(PortfolioRepository, "get_by_id", _pausing_get_portfolio):
            task_a = asyncio.create_task(_run_import_a())
            await asyncio.wait_for(import_a_locked.wait(), timeout=5.0)
            task_fs = asyncio.create_task(_run_fresh_start())

            # Fresh start must block on the account row lock before deleting anything.
            await asyncio.sleep(0.2)
            assert not fresh_start_done.is_set()

            release_import_a.set()
            _, fs_result = await asyncio.gather(task_a, task_fs)

        assert order == ["import_a_committed", "fresh_start_committed"]
        assert fs_result.trades_deleted == 1  # type: ignore[attr-defined]
        assert fs_result.import_result.trades_created == 1  # type: ignore[attr-defined]

        async with session_factory() as session:
            await _set_rls(session, user_id)
            symbols = list((await session.execute(select(Trade.symbol).where(Trade.account_id == account_id))).scalars().all())
        assert symbols == ["MSFT"]
    finally:
        release_import_a.set()
        await _cleanup_user(session_factory, user_id)
