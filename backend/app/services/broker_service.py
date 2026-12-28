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

"""Account-centric broker sync service.

Dispatches remote sync and connection tests through the broker adapter
registry based on the :attr:`~app.models.account.AccountType` of the account.
Adapters only fetch broker payloads; every sync terminates in
:meth:`ImportService.import_trades() <app.services.import_service.ImportService.import_trades>`.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import SCHEDULED_SYNC_TIMEOUT_SECONDS
from app.core.exceptions import AccountNotFoundError, ConfigurationError, ImportAlreadyRunningError, UpstreamServiceUnavailableError
from app.models.account import Account, AccountType
from app.repositories.account_repository import AccountRepository
from app.repositories.broker_import_run_repository import BrokerImportRunRepository
from app.schemas.broker import (
    BrokerConnectionTestRequest,
    BrokerConnectionTestResult,
    BrokerStatusResponse,
    BrokerSyncResult,
)
from app.services.brokers.contracts import BrokerAdapter, RemoteSyncCapability, SyncWindow
from app.services.brokers.credentials import require_portfolio_id
from app.services.brokers.registry import adapter_for_account_type
from app.services.brokers.schwab.oauth import SchwabOAuth
from app.services.import_service import ImportService
from app.services.sync_error_redaction import collect_account_secrets, format_safe_sync_error, redact_exception

logger = logging.getLogger(__name__)


class BrokerService:
    """Service layer for account-centric broker trade synchronisation.

    Broker credentials are loaded from encrypted
    :class:`~app.models.account_property.AccountProperty` records on the
    account by the resolved broker adapter.

    Args:
        session: An open :class:`~sqlalchemy.ext.asyncio.AsyncSession`
            managed by the caller.
    """

    def __init__(
        self,
        session: AsyncSession,
        *,
        record_manual_runs: bool = False,
        sync_timeout_seconds: float = SCHEDULED_SYNC_TIMEOUT_SECONDS,
    ) -> None:
        """Initialise with a database session.

        Args:
            session: The session to use for all operations within this
                request lifecycle.
            record_manual_runs: When ``True``, records a ``manual`` row in
                ``broker_import_runs``, committed before the broker is called
                and separately from any rolled-back import.
            sync_timeout_seconds: Maximum duration allowed for a recorded
                manual sync run before it is cancelled and marked failed.
        """
        self._session = session
        self._account_repo = AccountRepository(session)
        self._run_repo = BrokerImportRunRepository(session)
        self._schwab_oauth = SchwabOAuth(session)
        self._record_manual_runs = record_manual_runs
        self._sync_timeout_seconds = sync_timeout_seconds
        self.last_executions_created: int = 0

    async def _sync_account_core(
        self,
        account: Account,
        adapter: BrokerAdapter,
        remote_sync: RemoteSyncCapability,
        *,
        days: int,
        from_date: str | None,
        overwrite_manually_edited: bool,
    ) -> tuple[BrokerSyncResult, int]:
        """Fetch payload via ``remote_sync`` and import it through ``ImportService``."""
        payload = await remote_sync.fetch(account, SyncWindow(days=days, from_date=from_date), self._session)

        result = await ImportService(self._session).import_trades(
            content=payload.content,
            filename=payload.filename,
            broker=adapter.key,
            portfolio_id=require_portfolio_id(account),
            account_id=account.id,
            user_id=account.user_id,
            overwrite_manually_edited=overwrite_manually_edited,
        )
        executions_created = max(0, result.raw_transactions_created - result.raw_suppressed_skipped)
        self.last_executions_created = executions_created
        sync_result = BrokerSyncResult(
            imported_count=result.trades_created,
            skipped_count=result.trades_skipped,
            errors=[w for w in result.warnings if not w.startswith("protected_")],
            warnings=[w for w in result.warnings if w.startswith("protected_")],
            trades_protected_reconciled=result.trades_protected_reconciled,
            trades_protected_skipped=result.trades_protected_skipped,
            activity_log=result.activity_log,
        )
        return sync_result, executions_created

    async def sync_account(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        days: int = 30,
        from_date: str | None = None,
        overwrite_manually_edited: bool = False,
        refuse_if_running: bool = False,
    ) -> BrokerSyncResult:
        """Fetch the account's broker payload and import it.

        Args:
            account_id: UUID of the account to sync.
            user_id: UUID of the authenticated user (ownership check).
            days: Number of past days to fetch (default 30). Used when
                ``from_date`` is not provided or not supported by the broker.
            from_date: Optional explicit start date in ``YYYYMMDD`` format;
                honoured by brokers that support it (IBKR Flex).
            overwrite_manually_edited: When ``True``, trades that have been
                manually edited are overwritten instead of skipped.
            refuse_if_running: When ``True``, refuse at once if another import
                of the account is running, instead of importing after it. Only
                for recorded runs, because the run is what the next call sees.

        Returns:
            A :class:`~app.schemas.broker.BrokerSyncResult` summarising the
            sync outcome.

        Raises:
            :class:`~app.core.exceptions.AccountNotFoundError`: If the
                account does not exist or belongs to a different user.
            :class:`~app.core.exceptions.ConfigurationError`: If the account
                type does not support API sync or required credentials are
                missing / corrupted.
            :class:`~app.core.exceptions.UpstreamServiceUnavailableError`: If
                the broker is temporarily unavailable.
            :class:`~app.core.exceptions.ImportAlreadyRunningError`: If
                ``refuse_if_running`` is set and the account is busy.
        """
        if refuse_if_running and not self._record_manual_runs:
            raise ValueError("refuse_if_running needs recorded runs")
        account = await self._account_repo.get_by_id_with_properties(account_id, user_id)
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")
        adapter = adapter_for_account_type(account.type)
        remote_sync = adapter.remote_sync if adapter is not None else None
        if adapter is None or remote_sync is None:
            raise ConfigurationError(f"Account type {AccountType(account.type).value.upper()} does not support API sync.")

        if not self._record_manual_runs:
            sync_result, _ = await self._sync_account_core(
                account,
                adapter,
                remote_sync,
                days=days,
                from_date=from_date,
                overwrite_manually_edited=overwrite_manually_edited,
            )
            return sync_result

        if refuse_if_running:
            await self._refuse_if_running(account_id, user_id)

        secrets = collect_account_secrets(account)
        run = await self._run_repo.create_manual_run(account_id, user_id, started_at=datetime.now(UTC))
        run_id = run.id
        # Committed before the fetch: an interrupted sync stays visible, and no
        # transaction or lock on the account row is held while the broker answers.
        await self._session.commit()
        await self._set_rls_user(user_id)
        try:
            sync_result, executions_created = await asyncio.wait_for(
                self._sync_account_core(
                    account,
                    adapter,
                    remote_sync,
                    days=days,
                    from_date=from_date,
                    overwrite_manually_edited=overwrite_manually_edited,
                ),
                timeout=self._sync_timeout_seconds,
            )
        except Exception as exc:
            error_message = format_safe_sync_error(exc, secrets)
            await self._record_manual_failure(run_id, account_id, user_id, error_message)
            if isinstance(exc, TimeoutError):
                raise UpstreamServiceUnavailableError(error_message) from None
            redact_exception(exc, secrets)
            raise

        await self._run_repo.mark_success(
            run_id,
            user_id,
            finished_at=datetime.now(UTC),
            trades_created=sync_result.imported_count,
            executions_created=executions_created,
        )
        logger.info(
            "broker_sync.completed trigger=manual account_id=%s user_id=%s trades_created=%d executions_created=%d",
            account_id,
            user_id,
            sync_result.imported_count,
            executions_created,
        )
        return sync_result

    async def _refuse_if_running(self, account_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Lock the account until the new run is committed, or raise if another import holds it or is recorded as running.

        This must not wait for the lock: an import holds it while it stores
        trades, and a waiting call would then import a second time. A run older
        than the time limit has crashed and does not count.
        """
        if await self._account_repo.try_lock_by_id(account_id, user_id):
            time_limit = timedelta(seconds=SCHEDULED_SYNC_TIMEOUT_SECONDS)
            if not await self._run_repo.has_running_run_since(account_id, user_id, datetime.now(UTC) - time_limit):
                return
        raise ImportAlreadyRunningError("The account is busy with another import or change. Try again in a few minutes.")

    async def _set_rls_user(self, user_id: uuid.UUID) -> None:
        """Scope the current transaction to ``user_id``; a commit or rollback clears it."""
        await self._session.execute(text(f"SET LOCAL app.current_user_id = '{user_id}'"))  # noqa: S608

    async def _record_manual_failure(self, run_id: uuid.UUID, account_id: uuid.UUID, user_id: uuid.UUID, error_message: str) -> None:
        """Roll back the import and store the failure without hiding the original error."""
        logger.warning("broker_sync.failed trigger=manual account_id=%s user_id=%s error=%s", account_id, user_id, error_message)
        try:
            await self._session.rollback()
            await self._set_rls_user(user_id)
            await self._run_repo.mark_failed(run_id, user_id, finished_at=datetime.now(UTC), error_message=error_message)
            await self._session.commit()
        except Exception:  # noqa: BLE001  # the run then shows as interrupted; the caller still gets the sync error
            logger.exception("broker_sync.failure_not_recorded account_id=%s", account_id)

    async def test_connection(
        self,
        payload: BrokerConnectionTestRequest,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID,
    ) -> BrokerConnectionTestResult:
        """Validate broker credentials without persisting changes.

        Uses credentials provided in ``payload.properties`` and falls back to
        stored account properties when ``payload.account_id`` is supplied.
        """
        account: Account | None = None
        if payload.account_id is not None:
            account = await self._account_repo.get_by_id_with_properties(
                payload.account_id,
                user_id,
                portfolio_id,
            )
            if account is None:
                raise AccountNotFoundError(f"Account {payload.account_id} not found.")

        adapter = adapter_for_account_type(AccountType(payload.type))
        connection = adapter.connection if adapter is not None else None
        if connection is None:
            raise ConfigurationError(f"Account type {payload.type.upper()} does not support connection tests.")

        await connection.test(payload.properties or {}, account, self._session)
        return BrokerConnectionTestResult(success=True, message="Connection successful.")

    async def start_schwab_authorization(self, account_id: uuid.UUID, user_id: uuid.UUID) -> str:
        """Start Schwab OAuth and return the authorization URL."""
        return await self._schwab_oauth.start_authorization(account_id, user_id)

    async def complete_schwab_connection(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        redirect_url: str,
    ) -> None:
        """Complete Schwab OAuth from a pasted redirect URL (paste mode)."""
        await self._schwab_oauth.complete_connection(account_id, user_id, redirect_url)

    async def complete_schwab_callback(self, code: str, state: str) -> Account:
        """Complete Schwab OAuth from the registered callback (callback mode)."""
        return await self._schwab_oauth.complete_callback(code, state)

    async def get_schwab_status(self, account_id: uuid.UUID, user_id: uuid.UUID) -> BrokerStatusResponse:
        """Return whether the Schwab account has stored OAuth tokens."""
        return await self._schwab_oauth.get_status(account_id, user_id)

    async def disconnect_schwab(self, account_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Delete stored Schwab OAuth tokens for the account."""
        await self._schwab_oauth.disconnect(account_id, user_id)
