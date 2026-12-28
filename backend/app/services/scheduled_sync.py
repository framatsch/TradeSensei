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

"""In-process scheduler loop for automatic per-account broker syncs.

Relies strictly on :attr:`~app.services.brokers.contracts.BrokerAdapter.supports_scheduled_sync`
and never branches on a specific broker.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.constants import (
    SCHEDULED_SYNC_MAX_CATCHUP_DAYS,
    SCHEDULED_SYNC_MISSED_WINDOW_MINUTES,
    SCHEDULED_SYNC_POLL_INTERVAL_SECONDS,
    SCHEDULED_SYNC_TIMEOUT_SECONDS,
)
from app.repositories.account_repository import AccountRepository
from app.repositories.broker_import_run_repository import BrokerImportRunRepository
from app.repositories.user_repository import UserRepository
from app.schemas.account import AccountSettings
from app.services.broker_service import BrokerService
from app.services.brokers.registry import adapter_for_account_type
from app.services.sync_error_redaction import collect_account_secrets, format_safe_sync_error

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DueSlot:
    """Scheduled local day and corresponding UTC trigger instant."""

    slot_date: date
    scheduled_at_utc: datetime


@dataclass(frozen=True, slots=True)
class _DueAccount:
    account_id: uuid.UUID
    user_id: uuid.UUID
    slot_date: date
    lookback_days: int
    last_success_at: datetime | None
    secrets: tuple[str, ...]


def check_schedule_due(
    account_settings: AccountSettings,
    now_utc: datetime,
    *,
    missed_window_minutes: int = SCHEDULED_SYNC_MISSED_WINDOW_MINUTES,
) -> DueSlot | None:
    """Return the due slot if an account should run at ``now_utc``, else ``None``.

    Both the weekday check and ``slot_date`` use the scheduled local calendar
    day (not ``now_local.date()``), so a late-night slot made up after midnight
    belongs to the previous day.
    """
    if not account_settings.scheduled_sync_enabled:
        return None

    now_utc = now_utc.astimezone(UTC)
    tz = ZoneInfo(account_settings.scheduled_sync_timezone)
    now_local = now_utc.astimezone(tz)
    hour_str, minute_str = account_settings.scheduled_sync_time.split(":")
    hour = int(hour_str)
    minute = int(minute_str)
    weekdays = set(account_settings.scheduled_sync_weekdays)
    window = timedelta(minutes=missed_window_minutes)

    for day_offset in (0, -1):
        candidate_date = now_local.date() + timedelta(days=day_offset)
        if candidate_date.weekday() not in weekdays:
            continue
        scheduled_utc = datetime(
            candidate_date.year,
            candidate_date.month,
            candidate_date.day,
            hour,
            minute,
            tzinfo=tz,
            fold=0,
        ).astimezone(UTC)
        elapsed = now_utc - scheduled_utc
        if timedelta(0) <= elapsed < window:
            return DueSlot(slot_date=candidate_date, scheduled_at_utc=scheduled_utc)

    return None


def compute_sync_window(
    lookback_days: int,
    last_success_at: datetime | None,
    now_utc: datetime,
) -> tuple[int, str]:
    """Compute ``(days, from_date_YYYYMMDD)`` covering configured lookback or outage catch-up."""
    effective_days = lookback_days
    today_utc = now_utc.astimezone(UTC).date()
    if last_success_at is not None:
        days_since = max(0, (today_utc - last_success_at.astimezone(UTC).date()).days)
        effective_days = max(effective_days, days_since + 1)
    effective_days = max(1, min(SCHEDULED_SYNC_MAX_CATCHUP_DAYS, effective_days))
    from_date = (today_utc - timedelta(days=effective_days)).strftime("%Y%m%d")
    return effective_days, from_date


async def _set_rls_user(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Scope the current database transaction to ``user_id`` for RLS."""
    await session.execute(text(f"SET LOCAL app.current_user_id = '{user_id}'"))  # noqa: S608


async def _collect_due_accounts_for_user(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    now_utc: datetime,
) -> list[_DueAccount]:
    due_items: list[_DueAccount] = []
    async with session_factory() as session:
        await _set_rls_user(session, user_id)
        accounts = await AccountRepository(session).list_by_user(user_id)
        run_repo = BrokerImportRunRepository(session)
        for account in accounts:
            if not account.is_active:
                continue
            adapter = adapter_for_account_type(account.type)
            if adapter is None or not adapter.supports_scheduled_sync:
                continue
            try:
                cfg = AccountSettings.model_validate(account.settings or {})
            except ValidationError:
                logger.warning("scheduled_sync.invalid_settings account_id=%s user_id=%s", account.id, user_id)
                continue
            due = check_schedule_due(cfg, now_utc)
            if due is None:
                continue
            if await run_repo.has_scheduled_run_for_slot(account.id, user_id, due.slot_date):
                continue
            last_success_at = await run_repo.get_last_success_started_at(account.id, user_id)
            due_items.append(
                _DueAccount(
                    account_id=account.id,
                    user_id=user_id,
                    slot_date=due.slot_date,
                    lookback_days=cfg.scheduled_sync_lookback_days,
                    last_success_at=last_success_at,
                    secrets=tuple(collect_account_secrets(account)),
                )
            )
    return due_items


async def _execute_due_account(
    session_factory: async_sessionmaker[AsyncSession],
    item: _DueAccount,
    *,
    now_utc: datetime,
    timeout_seconds: float,
) -> bool:
    # Claim session: unique index guarantees exactly one worker runs this slot.
    async with session_factory() as claim_session:
        await _set_rls_user(claim_session, item.user_id)
        # Earlier accounts of this tick may have taken minutes; respect a pause made meanwhile.
        account = await AccountRepository(claim_session).get_by_id(item.account_id, item.user_id)
        if account is None or not account.is_active or not (account.settings or {}).get("scheduled_sync_enabled"):
            return False
        claimed = await BrokerImportRunRepository(claim_session).claim_scheduled_run(
            account_id=item.account_id,
            user_id=item.user_id,
            slot_date=item.slot_date,
            started_at=datetime.now(UTC),
        )
        await claim_session.commit()
    if claimed is None:
        return False

    days, from_date = compute_sync_window(item.lookback_days, item.last_success_at, now_utc)
    trades_created = 0
    executions_created = 0
    error_message: str | None = None

    # Sync session: isolated from the run row so a rolled-back import keeps its failure record.
    # Leaving the context rolls back; the outer try also covers a connection lost by a timeout.
    try:
        async with session_factory() as sync_session:
            await _set_rls_user(sync_session, item.user_id)
            broker_service = BrokerService(sync_session)
            result = await asyncio.wait_for(
                broker_service.sync_account(
                    account_id=item.account_id,
                    user_id=item.user_id,
                    days=days,
                    from_date=from_date,
                    overwrite_manually_edited=False,
                ),
                timeout=timeout_seconds,
            )
            trades_created = result.imported_count
            executions_created = broker_service.last_executions_created
            await sync_session.commit()
    except Exception as exc:  # noqa: BLE001  # one failing account must not stop other scheduled accounts
        error_message = format_safe_sync_error(exc, item.secrets)

    # Outcome session: commits success/failed state separately from the import transaction.
    async with session_factory() as outcome_session:
        await _set_rls_user(outcome_session, item.user_id)
        run_repo = BrokerImportRunRepository(outcome_session)
        if error_message is None:
            await run_repo.mark_success(
                claimed.id,
                item.user_id,
                finished_at=datetime.now(UTC),
                trades_created=trades_created,
                executions_created=executions_created,
            )
            logger.info(
                "broker_sync.completed trigger=scheduled account_id=%s user_id=%s slot_date=%s trades_created=%d executions_created=%d",
                item.account_id,
                item.user_id,
                item.slot_date.isoformat(),
                trades_created,
                executions_created,
            )
        else:
            await run_repo.mark_failed(
                claimed.id,
                item.user_id,
                finished_at=datetime.now(UTC),
                error_message=error_message,
            )
            logger.warning(
                "broker_sync.failed trigger=scheduled account_id=%s user_id=%s slot_date=%s error=%s",
                item.account_id,
                item.user_id,
                item.slot_date.isoformat(),
                error_message,
            )
        await outcome_session.commit()
    return True


async def run_scheduler_tick(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now_utc: datetime | None = None,
    timeout_seconds: float = SCHEDULED_SYNC_TIMEOUT_SECONDS,
) -> int:
    """Check all active users for due scheduled syncs and run them sequentially."""
    async with session_factory() as session:
        user_ids = await UserRepository(session).list_active_user_ids()

    executed = 0
    for user_id in user_ids:
        # Runs can take minutes, so the time is read again for every user and account.
        try:
            due_items = await _collect_due_accounts_for_user(session_factory, user_id, now_utc or datetime.now(UTC))
        except Exception:  # noqa: BLE001  # one user's data must not stop the others
            logger.exception("scheduled_sync.collect_error user_id=%s", user_id)
            continue
        for item in due_items:
            try:
                ran = await _execute_due_account(session_factory, item, now_utc=now_utc or datetime.now(UTC), timeout_seconds=timeout_seconds)
            except Exception:  # noqa: BLE001  # one failing account must not stop other scheduled accounts
                logger.exception("scheduled_sync.account_error account_id=%s", item.account_id)
                continue
            executed += int(ran)
    return executed


async def run_scheduler_loop(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    interval_seconds: float = SCHEDULED_SYNC_POLL_INTERVAL_SECONDS,
) -> None:
    """Run :func:`run_scheduler_tick` periodically until cancelled."""
    logger.info("scheduled_sync.loop_started interval_seconds=%s", interval_seconds)
    while True:
        try:
            await run_scheduler_tick(session_factory)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001  # keep the background loop alive across transient DB errors
            logger.exception("scheduled_sync.tick_error")
        await asyncio.sleep(interval_seconds)
