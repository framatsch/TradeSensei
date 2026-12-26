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

"""Async repository for the ``broker_import_runs`` table."""

import uuid
from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import exists, select, text
from sqlalchemy import update as sa_update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.broker_import_run import (
    BrokerImportRun,
    BrokerImportRunStatus,
    BrokerImportRunTrigger,
)


class BrokerImportRunRepository:
    """Data-access object for manual and scheduled broker sync run records."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialise the repository with an existing database session."""
        self._session = session

    async def claim_scheduled_run(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        slot_date: date,
        started_at: datetime,
    ) -> BrokerImportRun | None:
        """Atomically claim a scheduled run for ``(account_id, slot_date)``.

        Returns the inserted row when this worker won the claim, or ``None``
        when a scheduled run for that slot already exists.
        """
        stmt = (
            pg_insert(BrokerImportRun)
            .values(
                account_id=account_id,
                user_id=user_id,
                trigger=BrokerImportRunTrigger.SCHEDULED.value,
                slot_date=slot_date,
                status=BrokerImportRunStatus.RUNNING.value,
                started_at=started_at,
                trades_created=0,
                executions_created=0,
            )
            .on_conflict_do_nothing(
                index_elements=["account_id", "slot_date"],
                index_where=text("trigger = 'scheduled' AND slot_date IS NOT NULL"),
            )
            .returning(BrokerImportRun)
        )
        result = await self._session.execute(stmt)
        await self._session.flush()
        return result.scalar_one_or_none()

    async def create_manual_run(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        started_at: datetime,
    ) -> BrokerImportRun:
        """Insert a ``running`` record for a manually triggered sync."""
        run = BrokerImportRun(
            account_id=account_id,
            user_id=user_id,
            trigger=BrokerImportRunTrigger.MANUAL.value,
            slot_date=None,
            status=BrokerImportRunStatus.RUNNING.value,
            started_at=started_at,
            trades_created=0,
            executions_created=0,
        )
        self._session.add(run)
        await self._session.flush()
        return run

    async def mark_success(
        self,
        run_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        finished_at: datetime,
        trades_created: int,
        executions_created: int,
    ) -> None:
        """Transition a run row to ``success`` with final counts."""
        stmt = (
            sa_update(BrokerImportRun)
            .where(BrokerImportRun.id == run_id, BrokerImportRun.user_id == user_id)
            .values(
                status=BrokerImportRunStatus.SUCCESS.value,
                finished_at=finished_at,
                trades_created=trades_created,
                executions_created=executions_created,
                error_message=None,
            )
        )
        await self._session.execute(stmt)
        await self._session.flush()

    async def mark_failed(
        self,
        run_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        finished_at: datetime,
        error_message: str,
    ) -> None:
        """Transition a run row to ``failed`` with a redacted error message."""
        stmt = (
            sa_update(BrokerImportRun)
            .where(BrokerImportRun.id == run_id, BrokerImportRun.user_id == user_id)
            .values(
                status=BrokerImportRunStatus.FAILED.value,
                finished_at=finished_at,
                error_message=error_message,
            )
        )
        await self._session.execute(stmt)
        await self._session.flush()

    async def has_scheduled_run_for_slot(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        slot_date: date,
    ) -> bool:
        """Return whether a scheduled run already exists for ``(account_id, slot_date)``."""
        stmt = select(
            exists().where(
                BrokerImportRun.account_id == account_id,
                BrokerImportRun.user_id == user_id,
                BrokerImportRun.trigger == BrokerImportRunTrigger.SCHEDULED.value,
                BrokerImportRun.slot_date == slot_date,
            )
        )
        return bool(await self._session.scalar(stmt))

    async def has_running_run_since(self, account_id: uuid.UUID, user_id: uuid.UUID, started_after: datetime) -> bool:
        """Return whether a run of the account that started after the given time has not finished."""
        stmt = select(
            exists().where(
                BrokerImportRun.account_id == account_id,
                BrokerImportRun.user_id == user_id,
                BrokerImportRun.status == BrokerImportRunStatus.RUNNING.value,
                BrokerImportRun.started_at > started_after,
            )
        )
        return bool(await self._session.scalar(stmt))

    async def list_newest_runs(self, account_ids: Sequence[uuid.UUID], user_id: uuid.UUID) -> list[BrokerImportRun]:
        """Return the newest run of each account, whatever its status."""
        if not account_ids:
            return []
        stmt = (
            select(BrokerImportRun)
            .where(BrokerImportRun.account_id.in_(account_ids), BrokerImportRun.user_id == user_id)
            .distinct(BrokerImportRun.account_id)
            .order_by(BrokerImportRun.account_id, BrokerImportRun.started_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_last_success_started_at(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> datetime | None:
        """Return ``started_at`` of the newest successful run for ``account_id``."""
        stmt = (
            select(BrokerImportRun.started_at)
            .where(
                BrokerImportRun.account_id == account_id,
                BrokerImportRun.user_id == user_id,
                BrokerImportRun.status == BrokerImportRunStatus.SUCCESS.value,
            )
            .order_by(BrokerImportRun.started_at.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_latest_runs_for_accounts(
        self,
        account_ids: Sequence[uuid.UUID],
        user_id: uuid.UUID,
    ) -> list[BrokerImportRun]:
        """Return the newest run per ``(account_id, status)`` across ``account_ids``."""
        if not account_ids:
            return []
        stmt = (
            select(BrokerImportRun)
            .where(
                BrokerImportRun.account_id.in_(account_ids),
                BrokerImportRun.user_id == user_id,
            )
            .distinct(BrokerImportRun.account_id, BrokerImportRun.status)
            .order_by(
                BrokerImportRun.account_id,
                BrokerImportRun.status,
                BrokerImportRun.started_at.desc(),
            )
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
