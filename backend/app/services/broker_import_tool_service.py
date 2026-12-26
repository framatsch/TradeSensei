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

"""Broker import and its state for the MCP tools ``import_from_broker`` and ``list_accounts``."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.account_limit import account_limit_lifted
from app.core.constants import SCHEDULED_SYNC_TIMEOUT_SECONDS
from app.core.exceptions import AccountNotFoundError, ImportAlreadyRunningError, ImportNotPossibleError, UpstreamServiceUnavailableError
from app.models.account import Account
from app.models.broker_import_run import BrokerImportRun, BrokerImportRunStatus
from app.repositories.account_repository import AccountRepository
from app.repositories.broker_import_run_repository import BrokerImportRunRepository
from app.schemas.broker import BrokerSyncResult
from app.services.account_service import has_broker_access
from app.services.audit_service import AuditEventService, generate_request_id
from app.services.broker_service import BrokerService
from app.services.brokers.registry import adapter_for_account_type
from app.services.sync_error_redaction import collect_account_secrets, format_safe_sync_error


class BrokerImportToolService:
    """Starts the same import as the button in the web UI, but never beside a running one."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._account_repo = AccountRepository(session)
        self._run_repo = BrokerImportRunRepository(session)
        self._audit = AuditEventService()

    async def import_account(self, account_id: uuid.UUID, days: int, user_id: uuid.UUID, token_id: uuid.UUID) -> dict[str, Any]:
        """Import one account and commit, so that a reported import is really stored.

        Raises:
            AccountNotFoundError: If the session does not show the account.
            ImportNotPossibleError: If the account has no automatic import.
            ImportAlreadyRunningError: If the account is busy.
            UpstreamServiceUnavailableError: If the import failed. The message is free of access data.
        """
        if not await self._account_repo.list_owned_ids([account_id], user_id):
            raise AccountNotFoundError(f"Account {account_id} not found.")

        # The import also looks at trades of other accounts and at legs without an account, for example to find duplicates.
        with account_limit_lifted(self._session):
            account = await self._account_repo.get_owned(account_id, user_id)
            if account is None:
                raise AccountNotFoundError(f"Account {account_id} not found.")
            obstacle = _import_obstacle(account)
            if obstacle is not None:
                raise ImportNotPossibleError(obstacle)
            secrets = collect_account_secrets(account)
            try:
                result = await BrokerService(self._session, record_manual_runs=True).sync_account(account_id, user_id, days=days, refuse_if_running=True)
                await self._session.commit()
            except ImportAlreadyRunningError:
                raise
            except Exception as exc:
                # The run is stored as failed already, or shows as interrupted if the last commit failed.
                # Whatever is left of the transaction belongs to the failed import.
                message = format_safe_sync_error(exc, secrets)
                await self._session.rollback()
                self._write_audit("import.failed", account_id, user_id, token_id, None)
                # Without the original error: its text can contain addresses with access data.
                raise UpstreamServiceUnavailableError(message) from None
        self._write_audit("import.completed", account_id, user_id, token_id, result)
        return {
            "imported_count": result.imported_count,
            "skipped_count": result.skipped_count,
            "warnings": [*result.errors, *result.warnings],
        }

    async def import_states(self, accounts: Sequence[Account], user_id: uuid.UUID) -> dict[uuid.UUID, dict[str, Any]]:
        """Return ``can_import`` and ``last_import`` per account. The properties of the accounts must be loaded."""
        runs = {run.account_id: run for run in await self._run_repo.list_newest_runs([account.id for account in accounts], user_id)}
        return {
            account.id: {
                "can_import": _import_obstacle(account) is None,
                "last_import": _run_view(runs[account.id]) if account.id in runs else None,
            }
            for account in accounts
        }

    def _write_audit(self, action: str, account_id: uuid.UUID, user_id: uuid.UUID, token_id: uuid.UUID, result: BrokerSyncResult | None) -> None:
        self._audit.create_audit_event(
            action=action,
            user_id=user_id,
            email=None,
            resource_type="account",
            resource_id=account_id,
            ip_address=None,
            user_agent="mcp",
            request_id=generate_request_id(),
            status_code=200,
            method="POST",
            path="/mcp",
            metadata={
                "user_id": str(user_id),
                "account_id": str(account_id),
                "token_id": str(token_id),
                "imported_count": result.imported_count if result is not None else 0,
                "skipped_count": result.skipped_count if result is not None else 0,
            },
        )


def _import_obstacle(account: Account) -> str | None:
    """Return why the account cannot be imported automatically, or ``None``."""
    adapter = adapter_for_account_type(account.type)
    if not account.is_active:
        return "The account is inactive."
    if account.portfolio_id is None:
        return "The account belongs to no portfolio. The user can assign one in the settings."
    if adapter is None or adapter.remote_sync is None:
        return f"Accounts of the type {account.type.value} have no automatic import."
    if not has_broker_access(account):
        return "No broker access is stored for this account. The user can add it in the settings."
    return None


def _run_view(run: BrokerImportRun) -> dict[str, Any]:
    interrupted = run.status == BrokerImportRunStatus.RUNNING.value and datetime.now(UTC) - run.started_at >= timedelta(seconds=SCHEDULED_SYNC_TIMEOUT_SECONDS)
    return {
        "status": "interrupted" if interrupted else run.status,
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at is not None else None,
        "trades_created": run.trades_created,
        "error_message": "Interrupted" if interrupted else run.error_message,
    }
