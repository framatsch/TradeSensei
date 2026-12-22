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

"""Integration tests for scheduled sync, manual run recording, pausing, and RLS."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.exceptions import ConfigurationError, UpstreamServiceUnavailableError
from app.models.account import Account, AccountType
from app.models.account_property import AccountProperty
from app.models.broker_import_run import BrokerImportRun, BrokerImportRunStatus, BrokerImportRunTrigger
from app.models.broker_raw_transaction import BrokerRawTransaction
from app.models.logical_execution import LogicalExecution
from app.models.portfolio import Portfolio
from app.models.trade import Trade
from app.models.user import User
from app.repositories.broker_import_run_repository import BrokerImportRunRepository
from app.schemas.account import AccountSettings, AccountUpdate
from app.schemas.broker import BrokerSyncResult
from app.services.account_service import AccountService
from app.services.broker_service import BrokerService
from app.services.brokers.contracts import FetchedPayload
from app.services.brokers.ibkr.adapter import IBKRRemoteSync
from app.services.brokers.schwab.adapter import SchwabRemoteSync
from app.services.import_service import ImportService
from app.services.scheduled_sync import run_scheduler_tick
from app.utils.encryption import encrypt_token

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

_IBKR_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="SchedTest" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U4444444" fromDate="20260101" toDate="20261231" period="Annual">
      <Trades>
        <Trade accountId="U4444444" assetCategory="STK" symbol="SPY" conid="756733"
               tradeDate="20261218" dateTime="20261218;093000"
               quantity="2" tradePrice="500.00" ibCommission="-1.00"
               fifoPnlRealized="0" openCloseIndicator="O"
               buySell="BUY" transactionID="9400001" multiplier="1" currency="USD" />
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>
"""


async def _set_rls(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(text(f"SET LOCAL app.current_user_id = '{user_id}'"))  # noqa: S608


async def _seed_user(session_factory: async_sessionmaker[AsyncSession]) -> tuple[uuid.UUID, uuid.UUID]:
    suffix = uuid.uuid4().hex[:8]
    async with session_factory() as session:
        user = User(username=f"sched_{suffix}", email=f"sched_{suffix}@example.com", hashed_password="not-used-in-test")
        session.add(user)
        await session.flush()
        await _set_rls(session, user.id)
        portfolio = Portfolio(user_id=user.id, name="Sched Portfolio", base_currency="USD")
        session.add(portfolio)
        await session.commit()
        return user.id, portfolio.id


async def _seed_account(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    portfolio_id: uuid.UUID,
    account_type: AccountType,
    settings_dict: dict[str, Any],
    properties: dict[str, str] | None = None,
    name: str = "Sched Account",
) -> uuid.UUID:
    async with session_factory() as session:
        await _set_rls(session, user_id)
        account = Account(
            user_id=user_id,
            portfolio_id=portfolio_id,
            name=name,
            type=account_type,
            currency="USD",
            settings=settings_dict,
        )
        session.add(account)
        await session.flush()
        for k, v in (properties or {}).items():
            session.add(AccountProperty(account_id=account.id, key=k, value=encrypt_token(v)))
        await session.commit()
        return account.id


async def _cleanup_users(session_factory: async_sessionmaker[AsyncSession], *user_ids: uuid.UUID) -> None:
    for user_id in user_ids:
        async with session_factory() as session:
            await _set_rls(session, user_id)
            await session.execute(delete(BrokerImportRun).where(BrokerImportRun.user_id == user_id))
            await session.execute(delete(LogicalExecution).where(LogicalExecution.user_id == user_id))
            await session.execute(delete(BrokerRawTransaction).where(BrokerRawTransaction.user_id == user_id))
            await session.execute(delete(Trade).where(Trade.user_id == user_id))
            await session.execute(delete(Account).where(Account.user_id == user_id))
            await session.execute(delete(Portfolio).where(Portfolio.user_id == user_id))
            await session.execute(delete(User).where(User.id == user_id))
            await session.commit()


def _enabled_settings(*, time_str: str = "07:00", weekdays: list[int] | None = None, tz: str = "UTC", lookback: int = 7) -> dict[str, Any]:
    return {
        "scheduled_sync_enabled": True,
        "scheduled_sync_time": time_str,
        "scheduled_sync_weekdays": weekdays if weekdays is not None else [0, 1, 2, 3, 4],
        "scheduled_sync_timezone": tz,
        "scheduled_sync_lookback_days": lookback,
    }


async def test_lookback_passes_days_and_from_date_after_weekend_and_outage(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        monday = datetime(2026, 12, 21, 7, 5, tzinfo=UTC)
        friday = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
        account_id = await _seed_account(sf, user_id, portfolio_id, AccountType.IBKR, _enabled_settings(lookback=2))

        async with sf() as session:
            await _set_rls(session, user_id)
            run = await BrokerImportRunRepository(session).create_manual_run(account_id, user_id, friday)
            await BrokerImportRunRepository(session).mark_success(run.id, user_id, finished_at=friday, trades_created=0, executions_created=0)
            await session.commit()

        captured: list[dict[str, Any]] = []

        async def _fake_sync(self: BrokerService, **kwargs: Any) -> BrokerSyncResult:
            captured.append(kwargs)
            self.last_executions_created = 0
            return BrokerSyncResult(imported_count=0, skipped_count=0, errors=[])

        with patch.object(BrokerService, "sync_account", _fake_sync):
            await run_scheduler_tick(sf, now_utc=monday)

        # Two-day lookback after weekend must pass BOTH days=4 and from_date="20261217" (covering Friday).
        assert len(captured) == 1
        assert captured[0]["days"] == 4
        assert captured[0]["from_date"] == "20261217"
        assert captured[0]["overwrite_manually_edited"] is False

        # Ten-day outage (last success 10 days earlier, failed run 2 days earlier) -> days=11.
        outage_now = monday + timedelta(days=10)
        ten_days_earlier = outage_now - timedelta(days=10)
        outage_acc = await _seed_account(sf, user_id, portfolio_id, AccountType.SCHWAB, _enabled_settings(lookback=7), name="Outage Schwab")
        async with sf() as session:
            await _set_rls(session, user_id)
            repo = BrokerImportRunRepository(session)
            ok = await repo.create_manual_run(outage_acc, user_id, ten_days_earlier)
            await repo.mark_success(ok.id, user_id, finished_at=ten_days_earlier, trades_created=0, executions_created=0)
            failed = await repo.create_manual_run(outage_acc, user_id, outage_now - timedelta(days=2))
            await repo.mark_failed(failed.id, user_id, finished_at=outage_now - timedelta(days=2), error_message="Expired")
            await session.commit()

        captured.clear()
        with patch.object(BrokerService, "sync_account", _fake_sync):
            await run_scheduler_tick(sf, now_utc=outage_now)
        outage_calls = [c for c in captured if c["account_id"] == outage_acc]
        assert len(outage_calls) == 1
        assert outage_calls[0]["days"] == 11
        assert outage_calls[0]["from_date"] == (outage_now.date() - timedelta(days=11)).strftime("%Y%m%d")
        assert outage_calls[0]["overwrite_manually_edited"] is False
    finally:
        await _cleanup_users(sf, user_id)


async def test_hanging_run_times_out_and_next_account_still_runs(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        now = datetime(2026, 12, 22, 7, 5, tzinfo=UTC)
        acc_hang = await _seed_account(sf, user_id, portfolio_id, AccountType.IBKR, _enabled_settings(), name="Hang IBKR")
        acc_ok = await _seed_account(sf, user_id, portfolio_id, AccountType.SCHWAB, _enabled_settings(), name="Ok Schwab")

        async def _fake_sync(self: BrokerService, **kwargs: Any) -> BrokerSyncResult:
            if kwargs["account_id"] == acc_hang:
                await asyncio.sleep(2.0)
            self.last_executions_created = 3
            return BrokerSyncResult(imported_count=1, skipped_count=0, errors=[])

        with patch.object(BrokerService, "sync_account", _fake_sync):
            ran = await run_scheduler_tick(sf, now_utc=now, timeout_seconds=0.05)

        assert ran == 2
        async with sf() as session:
            await _set_rls(session, user_id)
            rows = {r.account_id: r for r in (await session.execute(select(BrokerImportRun).where(BrokerImportRun.user_id == user_id))).scalars().all()}
        assert rows[acc_hang].status == BrokerImportRunStatus.FAILED.value
        assert rows[acc_hang].error_message == "Sync timed out after 10 minutes."
        assert rows[acc_ok].status == BrokerImportRunStatus.SUCCESS.value
        assert rows[acc_ok].trades_created == 1
        assert rows[acc_ok].executions_created == 3
    finally:
        await _cleanup_users(sf, user_id)


async def test_two_workers_run_account_once_and_failed_run_not_retried_same_day(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        now = datetime(2026, 12, 22, 7, 5, tzinfo=UTC)
        account_id = await _seed_account(sf, user_id, portfolio_id, AccountType.IBKR, _enabled_settings())
        calls = 0

        async def _failing_sync(self: BrokerService, **kwargs: Any) -> BrokerSyncResult:
            nonlocal calls
            del kwargs
            calls += 1
            await asyncio.sleep(0.1)
            raise ConfigurationError("Broker unavailable")

        with patch.object(BrokerService, "sync_account", _failing_sync):
            r1, r2 = await asyncio.gather(
                run_scheduler_tick(sf, now_utc=now),
                run_scheduler_tick(sf, now_utc=now),
            )
            # Second tick 5 minutes later must NOT retry the failed slot.
            r3 = await run_scheduler_tick(sf, now_utc=now + timedelta(minutes=5))

        assert sorted([r1, r2]) == [0, 1]
        assert r3 == 0
        assert calls == 1

        async with sf() as session:
            await _set_rls(session, user_id)
            count = await session.scalar(select(func.count()).select_from(BrokerImportRun).where(BrokerImportRun.account_id == account_id))
        assert count == 1
    finally:
        await _cleanup_users(sf, user_id)


async def test_failing_account_redacts_secret_and_other_account_imports(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        now = datetime(2026, 12, 22, 7, 5, tzinfo=UTC)
        dummy_secret = "SCHWAB_SUPER_SECRET_XYZ"
        schwab_id = await _seed_account(
            sf,
            user_id,
            portfolio_id,
            AccountType.SCHWAB,
            _enabled_settings(),
            properties={"schwab_app_secret": dummy_secret},
            name="Schwab Fail",
        )
        ibkr_id = await _seed_account(
            sf,
            user_id,
            portfolio_id,
            AccountType.IBKR,
            _enabled_settings(),
            properties={"ibkr_flex_token": "IBKR_DUMMY_TOK", "ibkr_flex_query_id": "4242"},
            name="IBKR Ok",
        )

        with (
            patch.object(
                SchwabRemoteSync,
                "fetch",
                new=AsyncMock(side_effect=ConfigurationError(f"Login expired ({dummy_secret})")),
            ),
            patch.object(
                IBKRRemoteSync,
                "fetch",
                new=AsyncMock(return_value=FetchedPayload(content=_IBKR_XML, filename="flex_query_4242.xml")),
            ),
        ):
            await run_scheduler_tick(sf, now_utc=now)
            # Re-importing the exact same data next day creates 0 new trades and 0 new executions.
            await run_scheduler_tick(sf, now_utc=now + timedelta(days=1))

        async with sf() as session:
            await _set_rls(session, user_id)
            schwab_runs = list(
                (await session.execute(select(BrokerImportRun).where(BrokerImportRun.account_id == schwab_id).order_by(BrokerImportRun.slot_date.asc())))
                .scalars()
                .all()
            )
            ibkr_runs = list(
                (await session.execute(select(BrokerImportRun).where(BrokerImportRun.account_id == ibkr_id).order_by(BrokerImportRun.slot_date.asc())))
                .scalars()
                .all()
            )
            trade_count = await session.scalar(select(func.count()).select_from(Trade).where(Trade.account_id == ibkr_id))
            schwab_trades = await session.scalar(select(func.count()).select_from(Trade).where(Trade.account_id == schwab_id))

        assert schwab_runs[0].status == BrokerImportRunStatus.FAILED.value
        assert schwab_runs[0].error_message is not None
        assert dummy_secret not in schwab_runs[0].error_message
        assert "[REDACTED]" in schwab_runs[0].error_message
        assert schwab_trades == 0

        assert len(ibkr_runs) == 2
        assert ibkr_runs[0].status == BrokerImportRunStatus.SUCCESS.value
        assert ibkr_runs[0].trades_created == 1
        assert ibkr_runs[0].executions_created == 1
        assert ibkr_runs[1].status == BrokerImportRunStatus.SUCCESS.value
        assert ibkr_runs[1].trades_created == 0
        assert ibkr_runs[1].executions_created == 0
        assert trade_count == 1
    finally:
        await _cleanup_users(sf, user_id)


async def test_rolled_back_import_still_records_failed_run(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        now = datetime(2026, 12, 22, 7, 5, tzinfo=UTC)
        account_id = await _seed_account(sf, user_id, portfolio_id, AccountType.IBKR, _enabled_settings())
        orig_import = ImportService.import_trades

        async def _import_then_fail(self: ImportService, *args: Any, **kwargs: Any) -> Any:
            await orig_import(self, *args, **kwargs)
            raise RuntimeError("boom after inserting trades")

        with (
            patch.object(IBKRRemoteSync, "fetch", new=AsyncMock(return_value=FetchedPayload(content=_IBKR_XML, filename="x.xml"))),
            patch.object(ImportService, "import_trades", _import_then_fail),
        ):
            await run_scheduler_tick(sf, now_utc=now)

        async with sf() as session:
            await _set_rls(session, user_id)
            trade_count = await session.scalar(select(func.count()).select_from(Trade).where(Trade.account_id == account_id))
            run = await session.scalar(select(BrokerImportRun).where(BrokerImportRun.account_id == account_id))

        assert trade_count == 0
        assert run is not None
        assert run.status == BrokerImportRunStatus.FAILED.value
        assert run.error_message == "Sync failed due to an unexpected error."
    finally:
        await _cleanup_users(sf, user_id)


async def test_manual_sync_records_success_and_persists_failure_on_rollback(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        dummy_secret = "MANUAL_SECRET_KEY_789"
        account_id = await _seed_account(
            sf,
            user_id,
            portfolio_id,
            AccountType.IBKR,
            _enabled_settings(),
            properties={"ibkr_flex_token": dummy_secret, "ibkr_flex_query_id": "4242"},
        )

        # Success
        with patch.object(IBKRRemoteSync, "fetch", new=AsyncMock(return_value=FetchedPayload(content=_IBKR_XML, filename="x.xml"))):
            async with sf() as session:
                await _set_rls(session, user_id)
                await BrokerService(session, record_manual_runs=True).sync_account(account_id, user_id, days=7)
                await session.commit()

        # Failure after insert rolls back trades but commits failed run
        orig_import = ImportService.import_trades

        async def _fail(self: ImportService, *args: Any, **kwargs: Any) -> Any:
            await orig_import(self, *args, **kwargs)
            raise ConfigurationError(f"Failed with {dummy_secret}")

        with (
            patch.object(IBKRRemoteSync, "fetch", new=AsyncMock(return_value=FetchedPayload(content=_IBKR_XML, filename="x.xml"))),
            patch.object(ImportService, "import_trades", _fail),
            pytest.raises(ConfigurationError) as sync_error,
        ):
            async with sf() as session:
                await _set_rls(session, user_id)
                await BrokerService(session, record_manual_runs=True).sync_account(account_id, user_id, days=7)

        async with sf() as session:
            await _set_rls(session, user_id)
            runs = list(
                (await session.execute(select(BrokerImportRun).where(BrokerImportRun.account_id == account_id).order_by(BrokerImportRun.started_at.asc())))
                .scalars()
                .all()
            )
        assert len(runs) == 2
        assert runs[0].trigger == BrokerImportRunTrigger.MANUAL.value
        assert runs[0].status == BrokerImportRunStatus.SUCCESS.value
        assert runs[0].trades_created == 1
        assert runs[0].executions_created == 1
        assert runs[1].trigger == BrokerImportRunTrigger.MANUAL.value
        assert runs[1].status == BrokerImportRunStatus.FAILED.value
        assert runs[1].error_message is not None and dummy_secret not in runs[1].error_message
        assert str(sync_error.value) == "Failed with [REDACTED]"
    finally:
        await _cleanup_users(sf, user_id)


async def test_pausing_one_account_keeps_schedule_allows_manual_and_leaves_other_account_running(
    engine: object,
    setup_database: None,
) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        # Wednesday 08:15 UTC
        now = datetime(2026, 12, 23, 8, 15, tzinfo=UTC)
        ibkr_id = await _seed_account(
            sf,
            user_id,
            portfolio_id,
            AccountType.IBKR,
            _enabled_settings(time_str="08:15", weekdays=[0, 2, 4], lookback=14),
            name="Paused IBKR",
        )
        schwab_id = await _seed_account(
            sf,
            user_id,
            portfolio_id,
            AccountType.SCHWAB,
            _enabled_settings(time_str="08:15", weekdays=[0, 1, 2, 3, 4], lookback=7),
            name="Active Schwab",
        )

        # Pause only the IBKR account.
        async with sf() as session:
            await _set_rls(session, user_id)
            updated = await AccountService(session).update_account(
                ibkr_id,
                AccountUpdate(settings=AccountSettings(scheduled_sync_enabled=False)),
                user_id,
                portfolio_id,
            )
        assert updated.settings.scheduled_sync_enabled is False
        assert updated.settings.scheduled_sync_time == "08:15"
        assert updated.settings.scheduled_sync_weekdays == [0, 2, 4]
        assert updated.settings.scheduled_sync_lookback_days == 14

        with (
            patch.object(SchwabRemoteSync, "fetch", new=AsyncMock(side_effect=[FetchedPayload(content=b'{"accounts": []}', filename="s.json")])),
            patch.object(IBKRRemoteSync, "fetch", new=AsyncMock(return_value=FetchedPayload(content=_IBKR_XML, filename="i.xml"))),
        ):
            ran = await run_scheduler_tick(sf, now_utc=now)
            assert ran == 1

            # Manual sync still works for the paused IBKR account.
            async with sf() as session:
                await _set_rls(session, user_id)
                res = await BrokerService(session, record_manual_runs=True).sync_account(ibkr_id, user_id, days=7)
                await session.commit()
            assert res.imported_count == 1

        async with sf() as session:
            await _set_rls(session, user_id)
            ibkr_runs = list((await session.execute(select(BrokerImportRun).where(BrokerImportRun.account_id == ibkr_id))).scalars().all())
            schwab_runs = list((await session.execute(select(BrokerImportRun).where(BrokerImportRun.account_id == schwab_id))).scalars().all())

        assert len(ibkr_runs) == 1
        assert ibkr_runs[0].trigger == BrokerImportRunTrigger.MANUAL.value
        assert ibkr_runs[0].status == BrokerImportRunStatus.SUCCESS.value

        assert len(schwab_runs) == 1
        assert schwab_runs[0].trigger == BrokerImportRunTrigger.SCHEDULED.value
        assert schwab_runs[0].status == BrokerImportRunStatus.SUCCESS.value
    finally:
        await _cleanup_users(sf, user_id)


async def test_scheduler_works_under_non_superuser_rls_role(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    admin_sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_a, port_a = await _seed_user(admin_sf)
    user_b, port_b = await _seed_user(admin_sf)
    role_name = f"rls_sched_{uuid.uuid4().hex[:8]}"
    role_password = f"pw_{uuid.uuid4().hex}"
    non_super_engine: AsyncEngine | None = None

    try:
        now = datetime(2026, 12, 22, 7, 5, tzinfo=UTC)
        acc_a = await _seed_account(admin_sf, user_a, port_a, AccountType.IBKR, _enabled_settings(), name="UserA IBKR")
        acc_b = await _seed_account(admin_sf, user_b, port_b, AccountType.IBKR, _enabled_settings(time_str="12:00"), name="UserB IBKR")

        async with admin_sf() as session:
            await session.execute(text(f"CREATE ROLE {role_name} LOGIN PASSWORD '{role_password}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS"))
            await session.execute(text(f"GRANT USAGE ON SCHEMA public TO {role_name}"))
            await session.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role_name}"))
            await session.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role_name}"))
            await session.commit()

        url = make_url(settings.async_database_url).set(username=role_name, password=role_password)
        non_super_engine = create_async_engine(url, echo=False)
        non_super_sf = async_sessionmaker(bind=non_super_engine, class_=AsyncSession, expire_on_commit=False)

        # Without SET LOCAL, the non-superuser role sees 0 accounts and 0 runs.
        async with non_super_sf() as session:
            assert await session.scalar(select(func.count()).select_from(Account)) == 0
            assert await session.scalar(select(func.count()).select_from(BrokerImportRun)) == 0

        with patch.object(IBKRRemoteSync, "fetch", new=AsyncMock(return_value=FetchedPayload(content=_IBKR_XML, filename="rls.xml"))):
            ran = await run_scheduler_tick(non_super_sf, now_utc=now)
        assert ran == 1

        # User A sees own run and trade; User B sees none of User A's rows.
        async with non_super_sf() as session:
            await _set_rls(session, user_a)
            assert await session.scalar(select(func.count()).select_from(BrokerImportRun).where(BrokerImportRun.account_id == acc_a)) == 1
            assert await session.scalar(select(func.count()).select_from(Trade).where(Trade.account_id == acc_a)) == 1

        async with non_super_sf() as session:
            await _set_rls(session, user_b)
            assert await session.scalar(select(func.count()).select_from(BrokerImportRun)) == 0
            assert await session.scalar(select(func.count()).select_from(Account).where(Account.id == acc_b)) == 1
    finally:
        if non_super_engine is not None:
            await non_super_engine.dispose()
        await _cleanup_users(admin_sf, user_a, user_b)
        async with admin_sf() as session:
            await session.execute(text(f"DROP OWNED BY {role_name}"))
            await session.execute(text(f"DROP ROLE IF EXISTS {role_name}"))
            await session.commit()


async def test_two_manual_syncs_of_one_account_do_not_deadlock(engine: object, setup_database: None) -> None:
    """Both runs hold an FK lock on the account row before either import locks it."""
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        account_id = await _seed_account(sf, user_id, portfolio_id, AccountType.IBKR, _enabled_settings())
        both_fetching = asyncio.Barrier(2)

        async def _fetch(*args: Any, **kwargs: Any) -> FetchedPayload:
            await both_fetching.wait()
            return FetchedPayload(content=_IBKR_XML, filename="x.xml")

        async def _sync() -> BrokerSyncResult:
            async with sf() as session:
                await _set_rls(session, user_id)
                result = await BrokerService(session, record_manual_runs=True).sync_account(account_id, user_id, days=7)
                await session.commit()
                return result

        with patch.object(IBKRRemoteSync, "fetch", new=_fetch):
            results = await asyncio.wait_for(asyncio.gather(_sync(), _sync()), timeout=30)

        assert sorted(result.imported_count for result in results) == [0, 1]
    finally:
        await _cleanup_users(sf, user_id)


async def _run_rows(sf: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> dict[uuid.UUID, BrokerImportRun]:
    async with sf() as session:
        await _set_rls(session, user_id)
        return {run.account_id: run for run in (await session.execute(select(BrokerImportRun).where(BrokerImportRun.user_id == user_id))).scalars()}


async def test_timeout_while_waiting_for_the_account_lock_is_recorded(engine: object, setup_database: None) -> None:
    """The timeout cancels a real database call, for a scheduled and for a manual run."""
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        now = datetime(2026, 12, 22, 7, 5, tzinfo=UTC)
        scheduled_id = await _seed_account(sf, user_id, portfolio_id, AccountType.IBKR, _enabled_settings(), name="A locked")
        next_id = await _seed_account(sf, user_id, portfolio_id, AccountType.IBKR, _enabled_settings(), name="B free")
        manual_id = await _seed_account(sf, user_id, portfolio_id, AccountType.IBKR, {}, name="C manual")
        async with sf() as blocker:
            await _set_rls(blocker, user_id)
            await blocker.execute(select(Account.id).where(Account.id.in_([scheduled_id, manual_id])).with_for_update(key_share=True))
            with patch.object(IBKRRemoteSync, "fetch", new=AsyncMock(return_value=FetchedPayload(content=_IBKR_XML, filename="x.xml"))):
                assert await run_scheduler_tick(sf, now_utc=now, timeout_seconds=1.5) == 2
                async with sf() as session:
                    await _set_rls(session, user_id)
                    service = BrokerService(session, record_manual_runs=True, sync_timeout_seconds=0.5)
                    with pytest.raises(UpstreamServiceUnavailableError, match="timed out"):
                        await service.sync_account(manual_id, user_id, days=7)
        rows = await _run_rows(sf, user_id)
        assert rows[scheduled_id].status == BrokerImportRunStatus.FAILED.value
        assert rows[next_id].status == BrokerImportRunStatus.SUCCESS.value
        assert rows[manual_id].status == BrokerImportRunStatus.FAILED.value
    finally:
        await _cleanup_users(sf, user_id)


async def test_running_manual_sync_is_visible_before_the_broker_answers(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        account_id = await _seed_account(sf, user_id, portfolio_id, AccountType.IBKR, {})
        seen: list[str] = []

        async def _fetch(*args: Any, **kwargs: Any) -> FetchedPayload:
            seen.append((await _run_rows(sf, user_id))[account_id].status)
            return FetchedPayload(content=_IBKR_XML, filename="x.xml")

        with patch.object(IBKRRemoteSync, "fetch", new=_fetch):
            async with sf() as session:
                await _set_rls(session, user_id)
                await BrokerService(session, record_manual_runs=True).sync_account(account_id, user_id, days=7)
                await session.commit()
        assert seen == [BrokerImportRunStatus.RUNNING.value]
    finally:
        await _cleanup_users(sf, user_id)


async def test_account_paused_during_the_tick_is_not_synced(engine: object, setup_database: None) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    user_id, portfolio_id = await _seed_user(sf)
    try:
        ids = [await _seed_account(sf, user_id, portfolio_id, AccountType.IBKR, _enabled_settings(), name=name) for name in ("A", "B")]
        synced: list[uuid.UUID] = []

        async def _sync_and_pause_other(self: BrokerService, **kwargs: Any) -> BrokerSyncResult:
            synced.append(kwargs["account_id"])
            other = next(account_id for account_id in ids if account_id != kwargs["account_id"])
            async with sf() as session:
                await _set_rls(session, user_id)
                paused = AccountUpdate(settings=AccountSettings(scheduled_sync_enabled=False))
                await AccountService(session).update_account(other, paused, user_id, portfolio_id)
            return BrokerSyncResult(imported_count=0, skipped_count=0, errors=[])

        with patch.object(BrokerService, "sync_account", _sync_and_pause_other):
            assert await run_scheduler_tick(sf, now_utc=datetime(2026, 12, 22, 7, 5, tzinfo=UTC)) == 1
        assert len(synced) == 1
    finally:
        await _cleanup_users(sf, user_id)
