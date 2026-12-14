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


"""Link service for SnapTrade accounts.

Links one TradeSensei account to exactly one SnapTrade sub-account and
serves the discovery calls used by the account modals. The consumer key
never leaves the backend and is never logged or audited.
"""

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import (
    ACCOUNT_NUMBER_MAX_LENGTH,
    SNAPTRADE_ACCOUNT_ID_KEY,
    SNAPTRADE_AUTHORIZATION_ID_KEY,
    SNAPTRADE_BOUND_ACCOUNT_ID_KEY,
    SNAPTRADE_CLIENT_ID_KEY,
    SNAPTRADE_CONSUMER_KEY_KEY,
    SNAPTRADE_INSTITUTION_NAME_KEY,
)
from app.core.exceptions import AccountLinkConflictError, AccountNotFoundError, ConfigurationError, SnapTradeSubAccountNotFoundError
from app.models.account import Account, AccountType
from app.repositories.account_repository import AccountRepository
from app.schemas.account import AccountRead, AccountSettings
from app.schemas.snaptrade import (
    SnapTradeCredentialSource,
    SnapTradeCredentialsRequest,
    SnapTradePortalUrlRequest,
    SnapTradePortalUrlResponse,
    SnapTradeSubAccount,
)
from app.services.account_service import AccountService, read_property
from app.services.audit_service import AuditEventService, generate_request_id
from app.utils.encryption import encrypt_token
from app.utils.snaptrade_client import SnapTradeClient

logger = logging.getLogger(__name__)

_ACTIVE_LINK_KEYS = (SNAPTRADE_ACCOUNT_ID_KEY, SNAPTRADE_AUTHORIZATION_ID_KEY, SNAPTRADE_INSTITUTION_NAME_KEY)
_MASK_VISIBLE_DIGITS = 4


def _mask_number(number: object) -> str | None:
    if not isinstance(number, str) or not number:
        return None
    return f"{'*' * max(len(number) - _MASK_VISIBLE_DIGITS, 0)}{number[-_MASK_VISIBLE_DIGITS:]}"


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


class SnapTradeLinkService:
    """Credential resolution, discovery, portal URL and link/unlink for SnapTrade accounts."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialise with a database session managed by the caller."""
        self._session = session
        self._repo = AccountRepository(session)
        self._audit = AuditEventService()

    # -- credentials -----------------------------------------------------

    async def _client(self, user_id: uuid.UUID, request: SnapTradeCredentialsRequest) -> SnapTradeClient:
        """Build a client from supplied credentials first, then the stored ones of ``account_id``."""
        provided = {key: value.strip() for key, value in (request.properties or {}).items() if value and value.strip()}
        stored: Account | None = None
        if request.account_id is not None:
            stored = await self._owned_snaptrade_account(request.account_id, user_id)
        client_id = provided.get(SNAPTRADE_CLIENT_ID_KEY) or (read_property(stored, SNAPTRADE_CLIENT_ID_KEY) if stored else None)
        consumer_key = provided.get(SNAPTRADE_CONSUMER_KEY_KEY) or (read_property(stored, SNAPTRADE_CONSUMER_KEY_KEY) if stored else None)
        if not client_id or not consumer_key:
            raise ConfigurationError("SnapTrade Client ID and Consumer Key are required.")
        return SnapTradeClient(client_id, consumer_key)

    async def _owned_snaptrade_account(self, account_id: uuid.UUID, user_id: uuid.UUID) -> Account:
        account = await self._repo.get_by_id_with_properties(account_id, user_id, None)
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")
        if account.type != AccountType.SNAPTRADE:
            raise ConfigurationError("The referenced account is not a SnapTrade account.")
        return account

    async def list_credential_sources(self, user_id: uuid.UUID) -> list[SnapTradeCredentialSource]:
        """Return owned SnapTrade accounts with complete stored credentials (never the consumer key)."""
        sources: list[SnapTradeCredentialSource] = []
        for account in await self._repo.list_by_user_and_type(user_id, AccountType.SNAPTRADE):
            client_id = read_property(account, SNAPTRADE_CLIENT_ID_KEY)
            consumer_key = read_property(account, SNAPTRADE_CONSUMER_KEY_KEY)
            if client_id is None or consumer_key is None or account.portfolio_id is None:
                if account.properties:
                    logger.warning("Skipping SnapTrade account %s as credential source: incomplete or unreadable credentials.", account.id)
                continue
            sources.append(
                SnapTradeCredentialSource(
                    account_id=account.id,
                    account_name=account.name,
                    portfolio_id=account.portfolio_id,
                    portfolio_name=account.portfolio.name if account.portfolio is not None else "",
                    client_id=client_id,
                    is_active=account.is_active,
                )
            )
        return sources

    # -- discovery -------------------------------------------------------

    async def list_sub_accounts(self, user_id: uuid.UUID, request: SnapTradeCredentialsRequest) -> list[SnapTradeSubAccount]:
        """List SnapTrade sub-accounts with their link state among the caller's own accounts."""
        client = await self._client(user_id, request)
        remote_accounts = await client.list_accounts()
        authorizations = {str(a.get("id")): a for a in await client.list_authorizations()}

        linked: dict[str, Account] = {}
        for account in await self._repo.list_by_user_and_type(user_id, AccountType.SNAPTRADE):
            sub_id = read_property(account, SNAPTRADE_ACCOUNT_ID_KEY)
            if sub_id is not None:
                linked[sub_id] = account

        result: list[SnapTradeSubAccount] = []
        for remote in remote_accounts:
            sub_id = _str_or_none(remote.get("id"))
            if sub_id is None:
                continue
            authorization_id = _str_or_none(remote.get("brokerage_authorization"))
            authorization = authorizations.get(authorization_id or "", {})
            owner = linked.get(sub_id)
            result.append(
                SnapTradeSubAccount(
                    snaptrade_account_id=sub_id,
                    authorization_id=authorization_id,
                    institution_name=_str_or_none(remote.get("institution_name")),
                    name=_str_or_none(remote.get("name")),
                    number_masked=_mask_number(remote.get("number")),
                    authorization_disabled=authorization.get("disabled") is True,
                    linked_account_id=owner.id if owner else None,
                    linked_account_name=owner.name if owner else None,
                    linked_portfolio_name=(owner.portfolio.name if owner and owner.portfolio is not None else None),
                )
            )
        return result

    async def portal_url(self, user_id: uuid.UUID, request: SnapTradePortalUrlRequest) -> SnapTradePortalUrlResponse:
        """Return a Connection Portal URL, optionally reconnecting an existing authorization."""
        client = await self._client(user_id, request)
        return SnapTradePortalUrlResponse(redirect_uri=await client.login_url(reconnect=request.reconnect_authorization_id))

    # -- link / unlink ---------------------------------------------------

    async def link(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID,
        snaptrade_account_id: str,
    ) -> AccountRead:
        """Link ``account_id`` to a SnapTrade sub-account (strictly 1:1 per user).

        Raises:
            AccountNotFoundError: If the account is unknown/foreign, or the sub-account does not exist.
            ConfigurationError: If the account is not a SnapTrade account or lacks credentials.
            AccountLinkConflictError: If the sub-account is taken, or switching would mix ledgers.
        """
        target = await self._repo.get_by_id_with_properties(account_id, user_id, portfolio_id)
        if target is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")
        if target.type != AccountType.SNAPTRADE:
            raise ConfigurationError("Only SnapTrade accounts can be linked to a SnapTrade sub-account.")

        # Serialise concurrent link requests of the same user (includes deactivated accounts).
        locked = await self._repo.list_by_user_and_type(user_id, AccountType.SNAPTRADE, for_update=True)
        target_locked = next((account for account in locked if account.id == account_id), None)
        if target_locked is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")
        target = target_locked
        for other in locked:
            if other.id != account_id and read_property(other, SNAPTRADE_ACCOUNT_ID_KEY) == snaptrade_account_id:
                raise AccountLinkConflictError(f"This SnapTrade sub-account is already linked to account '{other.name}'.")

        if await self._repo.has_trades_or_raw_transactions(account_id, user_id):
            anchored = read_property(target, SNAPTRADE_BOUND_ACCOUNT_ID_KEY) or read_property(target, SNAPTRADE_ACCOUNT_ID_KEY)
            if anchored is not None and anchored != snaptrade_account_id:
                raise AccountLinkConflictError(
                    "This account already holds trades from another SnapTrade sub-account. Archive it and create a new account instead of switching the link."
                )

        client_id = read_property(target, SNAPTRADE_CLIENT_ID_KEY)
        consumer_key = read_property(target, SNAPTRADE_CONSUMER_KEY_KEY)
        if client_id is None or consumer_key is None:
            raise ConfigurationError("SnapTrade Client ID and Consumer Key must be stored before linking.")
        remote = await self._find_remote_account(SnapTradeClient(client_id, consumer_key), snaptrade_account_id)

        values: dict[str, str] = {
            SNAPTRADE_ACCOUNT_ID_KEY: snaptrade_account_id,
            SNAPTRADE_AUTHORIZATION_ID_KEY: _str_or_none(remote.get("brokerage_authorization")) or "",
            SNAPTRADE_BOUND_ACCOUNT_ID_KEY: snaptrade_account_id,
        }
        institution = _str_or_none(remote.get("institution_name"))
        if institution is not None:
            values[SNAPTRADE_INSTITUTION_NAME_KEY] = institution
        if not values[SNAPTRADE_AUTHORIZATION_ID_KEY]:
            raise ConfigurationError("SnapTrade did not return a brokerage connection for this sub-account.")
        for key, value in values.items():
            await self._repo.upsert_property(account_id, user_id, key, encrypt_token(value))
        if institution is None:
            await self._repo.delete_property(account_id, user_id, SNAPTRADE_INSTITUTION_NAME_KEY)
        number = _str_or_none(remote.get("number"))
        target.account_number = number[:ACCOUNT_NUMBER_MAX_LENGTH] if number else None
        self._session.add(target)
        await self._session.commit()

        self._emit("account.snaptrade_linked", user_id, account_id, portfolio_id, {"snaptrade_account_id": snaptrade_account_id})
        return await AccountService(self._session).get_account(account_id, user_id, portfolio_id)

    async def unlink(self, account_id: uuid.UUID, user_id: uuid.UUID, portfolio_id: uuid.UUID) -> AccountRead:
        """Remove the active link while keeping credentials, trades, journal and the bound marker."""
        account = await self._repo.lock_by_id(account_id, user_id, portfolio_id)
        if account is None:
            raise AccountNotFoundError(f"Account {account_id} not found.")
        if account.type != AccountType.SNAPTRADE:
            raise ConfigurationError("Only SnapTrade accounts can be unlinked from a SnapTrade sub-account.")
        for key in _ACTIVE_LINK_KEYS:
            await self._repo.delete_property(account_id, user_id, key)
        await self._session.flush()
        self._session.expire(account, ["properties"])
        account.account_number = None
        self._session.add(account)
        await self._repo.update_settings(account_id, user_id, AccountSettings(snaptrade_last_sync_at=None))
        await self._session.commit()
        self._session.expire_all()

        self._emit("account.snaptrade_unlinked", user_id, account_id, portfolio_id, {})
        return await AccountService(self._session).get_account(account_id, user_id, portfolio_id)

    @staticmethod
    async def _find_remote_account(client: SnapTradeClient, snaptrade_account_id: str) -> dict[str, Any]:
        for remote in await client.list_accounts():
            if remote.get("id") == snaptrade_account_id:
                return remote
        raise SnapTradeSubAccountNotFoundError("SnapTrade sub-account not found for these credentials.")

    def _emit(self, action: str, user_id: uuid.UUID, account_id: uuid.UUID, portfolio_id: uuid.UUID, metadata: dict[str, str]) -> None:
        self._audit.create_audit_event(
            action=action,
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
            path="snaptrade_link_service",
            metadata={"account_id": str(account_id), **metadata},
        )
