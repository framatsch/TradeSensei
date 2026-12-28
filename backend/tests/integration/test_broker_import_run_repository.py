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

"""Integration tests for BrokerImportRunRepository and its RLS policy."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountType
from app.models.broker_import_run import BrokerImportRun, BrokerImportRunStatus
from app.models.portfolio import Portfolio
from app.models.user import User
from app.repositories.broker_import_run_repository import BrokerImportRunRepository

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _seed_account(session: AsyncSession) -> tuple[User, Account]:
    suffix = uuid.uuid4().hex[:8]
    user = User(username=f"run_{suffix}", email=f"run_{suffix}@example.com", hashed_password="not-used-in-test")
    session.add(user)
    await session.flush()
    await session.execute(text(f"SET LOCAL app.current_user_id = '{user.id}'"))  # noqa: S608
    portfolio = Portfolio(user_id=user.id, name="Run Portfolio", base_currency="USD")
    session.add(portfolio)
    await session.flush()
    account = Account(user_id=user.id, portfolio_id=portfolio.id, name="Run IBKR", type=AccountType.IBKR, currency="USD")
    session.add(account)
    await session.flush()
    return user, account


async def test_claim_scheduled_run_is_unique_per_account_and_slot(db_session: AsyncSession) -> None:
    user, account = await _seed_account(db_session)
    repo = BrokerImportRunRepository(db_session)
    slot = date(2026, 12, 22)
    now = datetime(2026, 12, 22, 7, 0, tzinfo=UTC)

    first = await repo.claim_scheduled_run(account.id, user.id, slot, now)
    second = await repo.claim_scheduled_run(account.id, user.id, slot, now)
    next_day = await repo.claim_scheduled_run(account.id, user.id, date(2026, 12, 23), now)

    assert first is not None
    assert second is None
    assert next_day is not None
    assert await repo.has_scheduled_run_for_slot(account.id, user.id, slot) is True


async def test_manual_runs_do_not_collide_and_cascade_on_account_delete(db_session: AsyncSession) -> None:
    user, account = await _seed_account(db_session)
    repo = BrokerImportRunRepository(db_session)
    t0 = datetime(2026, 12, 22, 7, 0, tzinfo=UTC)

    r1 = await repo.create_manual_run(account.id, user.id, t0)
    r2 = await repo.create_manual_run(account.id, user.id, t0 + timedelta(minutes=1))
    await repo.mark_success(r1.id, user.id, finished_at=t0 + timedelta(seconds=5), trades_created=2, executions_created=4)
    await repo.mark_failed(r2.id, user.id, finished_at=t0 + timedelta(minutes=2), error_message="Expired login")

    latest = await repo.list_latest_runs_for_accounts([account.id], user.id)
    by_status = {r.status: r for r in latest}
    assert by_status[BrokerImportRunStatus.SUCCESS.value].trades_created == 2
    assert by_status[BrokerImportRunStatus.SUCCESS.value].executions_created == 4
    assert by_status[BrokerImportRunStatus.FAILED.value].error_message == "Expired login"
    assert await repo.get_last_success_started_at(account.id, user.id) == t0

    await db_session.delete(account)
    await db_session.flush()
    remaining = await db_session.scalar(select(func.count()).select_from(BrokerImportRun).where(BrokerImportRun.account_id == account.id))
    assert remaining == 0


async def test_broker_import_runs_rls_policy_exists(db_session: AsyncSession) -> None:
    row = await db_session.execute(
        text("SELECT policyname FROM pg_policies WHERE schemaname = 'public' AND tablename = 'broker_import_runs' AND policyname = 'user_isolation'")
    )
    assert row.scalar_one_or_none() == "user_isolation"
