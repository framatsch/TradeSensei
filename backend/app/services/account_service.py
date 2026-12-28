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

"""Business-logic service for trading account operations.

Provides CRUD operations on broker accounts, always scoped to the
authenticated user for data isolation.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import (
    GENERIC_ID_STRATEGY_KEY,
    HIDDEN_CREDENTIAL_PROPERTY_KEYS,
    SCHEDULED_SYNC_STALE_RUNNING_MINUTES,
    SCHWAB_TOKEN_SERVICE_API_KEY_KEY,
    SCHWAB_TOKEN_SERVICE_URL_KEY,
    SCHWAB_TOKEN_SOURCE_KEY,
    SCHWAB_TOKEN_SOURCE_PROPERTY_KEYS,
    SCHWAB_TOKEN_SOURCE_REMOTE_VALUE,
    SNAPTRADE_ACCOUNT_ID_KEY,
    SNAPTRADE_AUTHORIZATION_ID_KEY,
    SNAPTRADE_BOUND_ACCOUNT_ID_KEY,
    SNAPTRADE_CLIENT_ID_KEY,
    SNAPTRADE_CONSUMER_KEY_KEY,
    SNAPTRADE_INSTITUTION_NAME_KEY,
    WRITE_ONLY_PROPERTY_KEYS,
)
from app.core.exceptions import AccountNotFoundError, ConfigurationError
from app.models.account import Account, AccountType
from app.models.broker_import_run import BrokerImportRun, BrokerImportRunStatus
from app.repositories.account_repository import AccountRepository
from app.repositories.broker_import_run_repository import BrokerImportRunRepository
from app.repositories.broker_raw_transaction_repository import (
    BrokerRawTransactionRepository,
)
from app.repositories.execution import ExecutionRepository
from app.repositories.trade_repository import TradeRepository
from app.schemas.account import (
    AccountCreate,
    AccountCredentialsRead,
    AccountMetrics,
    AccountRead,
    AccountSettings,
    AccountSyncErrorSummary,
    AccountSyncSuccessSummary,
    AccountUpdate,
)
from app.schemas.common import CursorPage
from app.schemas.imports import ClearTradesResult
from app.schemas.snaptrade import SnapTradeLinkInfo
from app.services.audit_service import AuditEventService, generate_request_id
from app.services.brokers.registry import adapter_for_account_type
from app.services.brokers.schwab.token_service import validate_token_service_url
from app.utils.encryption import decrypt_token, encrypt_token


def read_property(account: Account, key: str) -> str | None:
    """Return a decrypted, non-blank property value, or ``None`` if missing/unreadable."""
    for prop in account.properties:
        if prop.key != key:
            continue
        try:
            value = decrypt_token(prop.value)
        except Exception:  # noqa: BLE001  # unreadable ciphertext is treated as missing; never logs key material
            return None
        return value if value.strip() else None
    return None


def _check_token_source(
    account_type: AccountType,
    requested: dict[str, str] | None,
    stored: Account | None,
) -> None:
    """Enforce the Schwab token-source rules on the resulting account properties.

    Token-source properties are only valid on Schwab accounts. When the resulting
    token source is ``remote``, a non-blank URL and API key must come from the
    request or from the stored properties, and a stored URL is validated again.

    Args:
        account_type: Account type after the request is applied.
        requested: Properties of the create/update request.
        stored: The stored account for an update, ``None`` on create.

    Raises:
        ConfigurationError: If a rule is violated.
    """
    requested = requested or {}
    if account_type != AccountType.SCHWAB:
        if SCHWAB_TOKEN_SOURCE_PROPERTY_KEYS & requested.keys():
            raise ConfigurationError("Token-source properties are only allowed for schwab accounts.")
        return

    def resulting(key: str) -> str | None:
        if key in requested:
            return requested[key].strip() or None
        return read_property(stored, key) if stored is not None else None

    if resulting(SCHWAB_TOKEN_SOURCE_KEY) != SCHWAB_TOKEN_SOURCE_REMOTE_VALUE:
        return
    url = resulting(SCHWAB_TOKEN_SERVICE_URL_KEY)
    if url is None:
        raise ConfigurationError(f"{SCHWAB_TOKEN_SERVICE_URL_KEY} is required when schwab_token_source is remote.")
    if resulting(SCHWAB_TOKEN_SERVICE_API_KEY_KEY) is None:
        raise ConfigurationError(f"{SCHWAB_TOKEN_SERVICE_API_KEY_KEY} is required when schwab_token_source is remote.")
    try:
        validate_token_service_url(url)
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc


def _check_scheduled_sync(
    account_type: AccountType,
    requested_settings: AccountSettings | None,
    stored: Account | None,
) -> None:
    """Reject enabling scheduled sync on brokers that do not declare support."""
    if requested_settings is not None and "scheduled_sync_enabled" in requested_settings.model_fields_set:
        enabled = requested_settings.scheduled_sync_enabled
    elif stored is not None and stored.settings:
        enabled = bool(stored.settings.get("scheduled_sync_enabled", False))
    else:
        enabled = False
    if not enabled:
        return
    adapter = adapter_for_account_type(account_type)
    if adapter is None or not adapter.supports_scheduled_sync:
        raise ConfigurationError("Scheduled sync is not supported for this broker.")


def _snaptrade_link(account: Account) -> SnapTradeLinkInfo | None:
    snaptrade_account_id = read_property(account, SNAPTRADE_ACCOUNT_ID_KEY)
    authorization_id = read_property(account, SNAPTRADE_AUTHORIZATION_ID_KEY)
    if snaptrade_account_id is None or authorization_id is None:
        return None
    return SnapTradeLinkInfo(
        snaptrade_account_id=snaptrade_account_id,
        authorization_id=authorization_id,
        institution_name=read_property(account, SNAPTRADE_INSTITUTION_NAME_KEY),
    )


def _summarize_runs(
    runs: Sequence[BrokerImportRun],
    now_utc: datetime,
) -> dict[uuid.UUID, tuple[AccountSyncSuccessSummary | None, AccountSyncErrorSummary | None]]:
    """Collapse latest run rows per account into last-success and last-error DTOs."""
    successes: dict[uuid.UUID, AccountSyncSuccessSummary] = {}
    errors: dict[uuid.UUID, AccountSyncErrorSummary] = {}
    stale_cutoff = timedelta(minutes=SCHEDULED_SYNC_STALE_RUNNING_MINUTES)

    for run in runs:
        trigger = cast(Literal["scheduled", "manual"], run.trigger)
        if run.status == BrokerImportRunStatus.SUCCESS.value:
            successes[run.account_id] = AccountSyncSuccessSummary(
                trigger=trigger,
                started_at=run.started_at,
                finished_at=run.finished_at or run.started_at,
                trades_created=run.trades_created,
                executions_created=run.executions_created,
            )
            continue

        candidate: AccountSyncErrorSummary | None = None
        if run.status == BrokerImportRunStatus.FAILED.value:
            candidate = AccountSyncErrorSummary(
                trigger=trigger,
                started_at=run.started_at,
                finished_at=run.finished_at,
                error_message=run.error_message or "Sync failed.",
            )
        elif run.status == BrokerImportRunStatus.RUNNING.value and (now_utc - run.started_at) >= stale_cutoff:
            candidate = AccountSyncErrorSummary(
                trigger=trigger,
                started_at=run.started_at,
                finished_at=None,
                error_message="Interrupted",
            )

        if candidate is not None:
            current = errors.get(run.account_id)
            if current is None or candidate.started_at > current.started_at:
                errors[run.account_id] = candidate

    account_ids = set(successes) | set(errors)
    return {aid: (successes.get(aid), errors.get(aid)) for aid in account_ids}


def has_broker_access(account: Account) -> bool:
    """Return whether access data for the broker is stored. It may still be incomplete or expired."""
    if account.type == AccountType.SNAPTRADE:
        return (
            _snaptrade_link(account) is not None
            and read_property(account, SNAPTRADE_CLIENT_ID_KEY) is not None
            and read_property(account, SNAPTRADE_CONSUMER_KEY_KEY) is not None
        )
    return bool(account.properties) and account.type != AccountType.GENERIC


def _build_account_read(
    account: Any,
    has_props: bool,
    run_summary: tuple[AccountSyncSuccessSummary | None, AccountSyncErrorSummary | None] = (None, None),
) -> AccountRead:
    """Build an :class:`AccountRead` DTO from an ORM instance.

    Converts the raw JSONB ``settings`` dict to an :class:`AccountSettings`
    object and sets the computed ``has_api_keys`` flag.

    Args:
        account: The ORM :class:`~app.models.account.Account` instance.
        has_props: Whether the account has stored broker credentials.

    Returns:
        A fully populated :class:`AccountRead` DTO.
    """
    item = AccountRead.model_validate(account)
    # Deserialise the JSONB settings blob — fall back to defaults if absent.
    raw_settings = getattr(account, "settings", None)
    if raw_settings:
        item.settings = AccountSettings.model_validate(raw_settings)
    else:
        item.settings = AccountSettings()
    item.has_api_keys = has_props and item.type != AccountType.GENERIC
    if item.type == AccountType.SNAPTRADE:
        item.snaptrade_link = _snaptrade_link(account)
        item.has_api_keys = has_broker_access(account)
    portfolio = getattr(account, "portfolio", None)
    if portfolio is not None:
        item.portfolio_name = getattr(portfolio, "name", None)
    item.last_sync_success, item.last_sync_error = run_summary
    return item


class AccountService:
    """Service layer for trading account management.

    All operations are scoped to a ``user_id`` so that users can only
    see and modify their own accounts.

    Args:
        session: An open :class:`AsyncSession` managed by the caller.
    """

    def __init__(self, session: AsyncSession) -> None:
        """Initialise with a database session.

        Args:
            session: The session to use for all operations.
        """
        self._repo = AccountRepository(session)
        self._run_repo = BrokerImportRunRepository(session)
        self._session = session
        self._trade_repo = TradeRepository(session)
        self._exec_repo = ExecutionRepository(session)
        self._raw_repo = BrokerRawTransactionRepository(session)
        self._audit = AuditEventService()

    async def list_accounts(
        self,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
    ) -> CursorPage[AccountRead]:
        """Return all accounts owned by the given user.

        Each :class:`~app.schemas.account.AccountRead` item has its
        ``has_api_keys`` flag set to ``True`` when the account has at least
        one stored :class:`~app.models.account_property.AccountProperty`.

        Args:
            user_id: UUID of the authenticated user.

        Returns:
            A :class:`~app.schemas.common.CursorPage` of
            :class:`~app.schemas.account.AccountRead` DTOs.
            The full list is returned (no cursor pagination needed for
            a per-user account list, which is typically small).
        """
        # TODO: Implement true cursor-based pagination — currently all accounts
        # are returned in a single page without any cursor filtering.
        accounts = await self._repo.list_by_user(user_id, portfolio_id)
        runs = await self._run_repo.list_latest_runs_for_accounts([a.id for a in accounts], user_id)
        summaries = _summarize_runs(runs, datetime.now(UTC))
        items: list[AccountRead] = [_build_account_read(a, len(a.properties) > 0, summaries.get(a.id, (None, None))) for a in accounts]
        return CursorPage[AccountRead](
            items=items,
            next_cursor=None,
            total=len(items),
        )

    async def get_account(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
    ) -> AccountRead:
        """Retrieve a single account by ID, scoped to the requesting user.

        The ``has_api_keys`` flag is set to ``True`` if the account has at
        least one stored :class:`~app.models.account_property.AccountProperty`.

        Args:
            account_id: UUID of the account to retrieve.
            user_id: UUID of the authenticated user.

        Returns:
            A :class:`~app.schemas.account.AccountRead` DTO.

        Raises:
            :class:`~app.core.exceptions.AccountNotFoundError`: If no
                account with that ID exists for the requesting user.
        """
        account = await self._repo.get_by_id(account_id, user_id, portfolio_id)
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")
        runs = await self._run_repo.list_latest_runs_for_accounts([account.id], user_id)
        summaries = _summarize_runs(runs, datetime.now(UTC))
        return _build_account_read(account, len(account.properties) > 0, summaries.get(account.id, (None, None)))

    async def get_account_credentials(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID,
    ) -> AccountCredentialsRead:
        """Return decrypted account credentials for the owning user.

        Args:
            account_id: UUID of the account.
            user_id: UUID of the authenticated user.
            portfolio_id: UUID of the portfolio containing the account.

        Returns:
            A DTO containing plaintext credential properties.

        Raises:
            AccountNotFoundError: If the account does not exist for this user.
        """
        account = await self._repo.get_by_id_with_properties(account_id, user_id, portfolio_id)
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")

        properties: dict[str, str] = {}
        stored_write_only: list[str] = []
        for prop in account.properties:
            if prop.key in WRITE_ONLY_PROPERTY_KEYS:
                stored_write_only.append(prop.key)
                continue
            if prop.key in HIDDEN_CREDENTIAL_PROPERTY_KEYS:
                continue
            properties[prop.key] = decrypt_token(prop.value)
        return AccountCredentialsRead(properties=properties, stored_write_only_keys=sorted(stored_write_only))

    async def create_account(
        self,
        data: AccountCreate,
        user_id: uuid.UUID,
    ) -> AccountRead:
        """Create a new trading account for the given user.

        If ``data.properties`` is provided, each key-value pair is encrypted
        and persisted as an :class:`~app.models.account_property.AccountProperty`
        record.  Commits the session after all writes.

        Args:
            data: Validated account creation payload.
            user_id: UUID of the authenticated user.

        Returns:
            A :class:`~app.schemas.account.AccountRead` DTO for the
            newly created account.
        """
        _check_token_source(data.type, data.properties, None)
        _check_scheduled_sync(data.type, data.settings, None)
        properties = data.properties
        if data.copy_credentials_from_account_id is not None:
            properties = await self._copy_snaptrade_credentials(data.copy_credentials_from_account_id, user_id)
        account = await self._repo.create(data, user_id)
        if properties:
            for key, value in properties.items():
                await self._repo.upsert_property(
                    account.id,
                    user_id,
                    key,
                    encrypt_token(value),
                )
        # Persist settings if provided
        if data.settings is not None:
            await self._repo.update_settings(account.id, user_id, data.settings)
        await self._session.commit()
        # Re-fetch with selectinload so that account.properties is eagerly
        # loaded in the async context — bare refresh() does not load relations.
        refreshed = await self._repo.get_by_id(account.id, user_id)
        if refreshed is None:
            raise RuntimeError(f"Account {account.id} disappeared after creation/update.")
        runs = await self._run_repo.list_latest_runs_for_accounts([refreshed.id], user_id)
        summaries = _summarize_runs(runs, datetime.now(UTC))
        return _build_account_read(refreshed, len(refreshed.properties) > 0, summaries.get(refreshed.id, (None, None)))

    async def _copy_snaptrade_credentials(self, source_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, str]:
        """Return the decrypted SnapTrade credential pair of an owned source account.

        Only the two credential keys are returned — link data, account number
        and settings are never copied.

        Raises:
            AccountNotFoundError: If the source is missing or not owned by the user.
            ConfigurationError: If the source is not a complete SnapTrade account.
        """
        source = await self._repo.get_by_id_with_properties(source_id, user_id, None)
        if source is None:
            raise AccountNotFoundError(f"Account {source_id} not found.")
        if source.type != AccountType.SNAPTRADE:
            raise ConfigurationError("Credentials can only be copied from a SnapTrade account.")
        client_id = read_property(source, SNAPTRADE_CLIENT_ID_KEY)
        consumer_key = read_property(source, SNAPTRADE_CONSUMER_KEY_KEY)
        if client_id is None or consumer_key is None:
            raise ConfigurationError("The source account has no complete SnapTrade credentials.")
        return {SNAPTRADE_CLIENT_ID_KEY: client_id, SNAPTRADE_CONSUMER_KEY_KEY: consumer_key}

    async def update_account(
        self,
        account_id: uuid.UUID,
        data: AccountUpdate,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
    ) -> AccountRead:
        """Apply a partial update to an account owned by the given user.

        If ``data.properties`` is provided, each key-value pair is upserted
        (encrypted) as :class:`~app.models.account_property.AccountProperty`
        records.  Existing properties not included in the update payload are
        left unchanged.  Commits the session after all writes.

        Args:
            account_id: UUID of the account to update.
            data: Validated partial update payload.
            user_id: UUID of the authenticated user.

        Returns:
            A :class:`~app.schemas.account.AccountRead` DTO reflecting
            the updated state.

        Raises:
            :class:`~app.core.exceptions.AccountNotFoundError`: If no
                account with that ID exists for the requesting user.
        """
        account = await self._repo.get_by_id(account_id, user_id, portfolio_id)
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")
        target_type = data.type if data.type is not None else account.type
        credential_properties = [prop for prop in account.properties if prop.key != GENERIC_ID_STRATEGY_KEY]
        if target_type == AccountType.GENERIC and (data.properties or credential_properties):
            raise ConfigurationError("Generic accounts do not accept credentials; remove stored credentials before changing the account type")
        if (data.type is not None and data.type != account.type) and AccountType.SNAPTRADE in (data.type, account.type):
            raise ConfigurationError("The account type cannot be changed to or from snaptrade.")
        if target_type == AccountType.SNAPTRADE and data.account_number is not None:
            raise ConfigurationError("SnapTrade accounts take their account number from the linked sub-account.")
        _check_token_source(target_type, data.properties, account)
        _check_scheduled_sync(target_type, data.settings, account)
        properties_update = {key: value for key, value in (data.properties or {}).items() if key not in WRITE_ONLY_PROPERTY_KEYS or value.strip() != ""}
        updated = await self._repo.update(account, data)
        if properties_update:
            for key, value in properties_update.items():
                await self._repo.upsert_property(
                    updated.id,
                    user_id,
                    key,
                    encrypt_token(value),
                )
        # Persist settings if provided (merge with existing via repo)
        if data.settings is not None:
            await self._repo.update_settings(updated.id, user_id, data.settings)
        await self._session.commit()
        # Re-fetch with selectinload so that updated.properties is eagerly
        # loaded in the async context — bare refresh() does not load relations.
        refreshed = await self._repo.get_by_id(updated.id, user_id)
        if refreshed is None:
            raise RuntimeError(f"Account {updated.id} disappeared after creation/update.")
        runs = await self._run_repo.list_latest_runs_for_accounts([refreshed.id], user_id)
        summaries = _summarize_runs(runs, datetime.now(UTC))
        return _build_account_read(refreshed, len(refreshed.properties) > 0, summaries.get(refreshed.id, (None, None)))

    async def delete_account(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
    ) -> None:
        """Delete an account owned by the given user.

        Args:
            account_id: UUID of the account to delete.
            user_id: UUID of the authenticated user.

        Raises:
            :class:`~app.core.exceptions.AccountNotFoundError`: If no
                account with that ID exists for the requesting user.
        """
        account = await self._repo.get_by_id(account_id, user_id, portfolio_id)
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")
        await self._repo.delete(account)
        await self._session.commit()

    async def clear_account_trades(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
    ) -> ClearTradesResult:
        """Delete all trades, executions, and raw transactions for an account.

        The account row itself remains unchanged.

        Args:
            account_id: UUID of the account to clear.
            user_id: UUID of the authenticated user.
            portfolio_id: Optional portfolio scope used for ownership checks.

        Returns:
            Deletion counts for trades and executions.

        Raises:
            AccountNotFoundError: If no account with that ID exists for user.
        """
        account = await self._repo.lock_by_id(account_id, user_id, portfolio_id)
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")

        async with self._session.begin_nested():
            executions_deleted = await self._exec_repo.delete_all_for_account(
                user_id=user_id,
                account_id=account_id,
            )
            trades_deleted = await self._trade_repo.delete_by_user_account(
                user_id=user_id,
                account_id=account_id,
                include_manually_edited=True,
            )
            await self._raw_repo.delete_by_user_account(
                user_id=user_id,
                account_id=account_id,
            )
            await self._repo.delete_property(account_id, user_id, GENERIC_ID_STRATEGY_KEY)
            if account.type == AccountType.SNAPTRADE:
                await self._repo.delete_property(account_id, user_id, SNAPTRADE_BOUND_ACCOUNT_ID_KEY)
                await self._repo.update_settings(account_id, user_id, AccountSettings(snaptrade_last_sync_at=None))

        # Property deletion does not update an eagerly loaded relationship.
        # Expire it so read-only previews in the same session see the reset.
        self._session.expire(account, ["properties"])

        self._audit.create_audit_event(
            action="account.trades_cleared",
            user_id=user_id,
            email=None,
            resource_type="account",
            resource_id=account_id,
            parent_resource_type="portfolio",
            parent_resource_id=portfolio_id,
            ip_address=None,
            user_agent=None,
            request_id=generate_request_id(),
            status_code=200,
            method="SYSTEM",
            path="account_service.clear_account_trades",
            metadata={
                "account_id": str(account_id),
                "trades_deleted": trades_deleted,
                "executions_deleted": executions_deleted,
            },
        )

        return ClearTradesResult(
            trades_deleted=trades_deleted,
            executions_deleted=executions_deleted,
        )

    async def get_metrics(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
    ) -> AccountMetrics:
        """Calculate and return aggregate cash metrics for a single account.

        Args:
            account_id: UUID of the account.
            user_id: UUID of the authenticated user.

        Returns:
            An :class:`~app.schemas.account.AccountMetrics` DTO.

        Raises:
            :class:`~app.core.exceptions.AccountNotFoundError`: If no
                account with that ID exists for the requesting user.
        """
        account = await self._repo.get_by_id(account_id, user_id, portfolio_id)
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")

        return await self._repo.get_metrics(account_id, user_id)
