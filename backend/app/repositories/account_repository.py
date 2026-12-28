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

"""Async repository for the ``accounts`` table.

All methods receive an :class:`AsyncSession` from the service layer and
are scoped to a specific ``user_id`` for data isolation.  No business
logic lives here.
"""

import uuid
from collections.abc import Collection
from typing import Any

from sqlalchemy import bindparam, exists, func, select, text
from sqlalchemy import update as sa_update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.account import Account, AccountType
from app.models.account_property import AccountProperty
from app.models.broker_raw_transaction import BrokerRawTransaction
from app.models.portfolio import Portfolio
from app.models.trade import Trade
from app.schemas.account import (
    AccountCreate,
    AccountMetrics,
    AccountSettings,
    AccountUpdate,
)


class AccountRepository:
    """Data-access object for the ``accounts`` table.

    Every query is scoped to a ``user_id`` so that users can never see
    or modify each other's accounts.

    Args:
        session: An open :class:`AsyncSession` managed by the caller.
    """

    def __init__(self, session: AsyncSession) -> None:
        """Initialise the repository with an existing session.

        Args:
            session: The database session to use for all queries.
        """
        self._session = session

    async def get_by_id(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
    ) -> Account | None:
        """Retrieve a single account by primary key, scoped to a user.

        Eagerly loads associated :class:`~app.models.account_property.AccountProperty`
        records so that the service layer can inspect them without additional
        round-trips.

        Args:
            account_id: UUID of the account to fetch.
            user_id: UUID of the requesting user — enforces isolation.

        Returns:
            The matching :class:`Account`, or ``None`` if not found or
            not owned by the given user.
        """
        stmt = (
            select(Account)
            .options(
                selectinload(Account.properties),
                selectinload(Account.portfolio),
            )
            .join(Portfolio, Account.portfolio_id == Portfolio.id)
            .where(
                Account.id == account_id,
                Portfolio.user_id == user_id,
            )
        )
        if portfolio_id is not None:
            stmt = stmt.where(Account.portfolio_id == portfolio_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_owned_ids(self, account_ids: Collection[uuid.UUID], user_id: uuid.UUID) -> set[uuid.UUID]:
        """Return those of the given ids that are accounts of the user."""
        if not account_ids:
            return set()
        stmt = select(Account.id).where(Account.id.in_(account_ids), Account.user_id == user_id)
        return set((await self._session.execute(stmt)).scalars().all())

    async def list_ids_of_portfolio(self, portfolio_id: uuid.UUID, user_id: uuid.UUID) -> list[uuid.UUID]:
        """Return the ids of all accounts of a portfolio, active or not, in a fixed order."""
        stmt = select(Account.id).where(Account.portfolio_id == portfolio_id, Account.user_id == user_id).order_by(Account.id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_owned(self, account_id: uuid.UUID, user_id: uuid.UUID) -> Account | None:
        """Retrieve an owned account with its properties, whether or not it has a portfolio."""
        stmt = select(Account).where(Account.id == account_id, Account.user_id == user_id).options(selectinload(Account.properties))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_with_properties(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
    ) -> Account | None:
        """Retrieve an owned account with its properties eagerly loaded."""
        return await self.get_by_id(account_id, user_id, portfolio_id)

    async def lock_by_id(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID | None,
    ) -> Account | None:
        """Lock an owned account until transaction end and reload its properties.

        Uses ``FOR NO KEY UPDATE``: callers still exclude each other, but rows
        referencing the account (such as sync run records) can be inserted
        concurrently. ``FOR UPDATE`` would deadlock two recorded manual syncs.
        """
        stmt = select(Account).where(Account.id == account_id, Account.user_id == user_id)
        if portfolio_id is not None:
            stmt = stmt.where(Account.portfolio_id == portfolio_id)
        result = await self._session.execute(stmt.with_for_update(key_share=True))
        if result.scalar_one_or_none() is None:
            return None
        refreshed = await self._session.execute(stmt.options(selectinload(Account.properties)).execution_options(populate_existing=True))
        return refreshed.scalar_one_or_none()

    async def try_lock_by_id(self, account_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """Lock an owned account until transaction end, or return ``False`` at once if another transaction holds it."""
        stmt = select(Account.id).where(Account.id == account_id, Account.user_id == user_id)
        result = await self._session.execute(stmt.with_for_update(key_share=True, skip_locked=True))
        return result.scalar_one_or_none() is not None

    async def list_by_user(
        self,
        user_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
    ) -> list[Account]:
        """Return all accounts owned by the given user.

        Eagerly loads associated :class:`~app.models.account_property.AccountProperty`
        records so that the service layer can compute ``has_api_keys`` without
        additional round-trips.

        Results are ordered by ``created_at`` ascending so the list is
        stable across calls.

        Args:
            user_id: UUID of the user whose accounts to list.

        Returns:
            A list of :class:`Account` ORM instances (may be empty).
        """
        stmt = (
            select(Account)
            .options(
                selectinload(Account.properties),
                selectinload(Account.portfolio),
            )
            .where(Account.user_id == user_id)
            .order_by(Account.created_at.asc())
        )
        if portfolio_id is not None:
            stmt = stmt.where(Account.portfolio_id == portfolio_id)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def create(self, data: AccountCreate, user_id: uuid.UUID) -> Account:
        """Persist a new account and return the flushed ORM instance.

        The session is *flushed* so the database assigns server defaults
        but not committed — the service layer commits.

        Args:
            data: Validated account creation payload.
            user_id: UUID of the owning user.

        Returns:
            The newly created :class:`Account` with all server defaults
            populated.
        """
        portfolio_row = await self._session.execute(
            select(Portfolio.id, Portfolio.base_currency).where(
                Portfolio.id == data.portfolio_id,
                Portfolio.user_id == user_id,
            )
        )
        portfolio_result = portfolio_row.one_or_none()
        if portfolio_result is None:
            raise ValueError("Portfolio not found.")

        account = Account(
            user_id=user_id,
            portfolio_id=data.portfolio_id,
            name=data.name,
            account_number=data.account_number,
            type=data.type,
            currency=portfolio_result.base_currency,
        )
        self._session.add(account)
        await self._session.flush()
        await self._session.refresh(account)
        return account

    async def update(
        self,
        account: Account,
        data: AccountUpdate,
    ) -> Account:
        """Apply a partial update to an existing account.

        Only fields explicitly set in *data* (non-``None``) are written.
        The ``properties`` field is excluded here — it is handled separately
        by the service layer via :meth:`upsert_property`.
        The session is flushed but not committed.

        Args:
            account: The ORM instance to update.
            data: Validated partial update payload.

        Returns:
            The updated :class:`Account` instance after flush.
        """
        update_dict = data.model_dump(exclude_unset=True, exclude={"properties", "settings"})
        for field, value in update_dict.items():
            setattr(account, field, value)
        self._session.add(account)
        await self._session.flush()
        await self._session.refresh(account)
        return account

    async def update_settings(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        settings: AccountSettings,
    ) -> None:
        """Persist import/sync settings for an account as a JSONB blob.

        Merges the provided settings with any existing settings stored on
        the row (right-hand value wins on conflict).  The session is
        flushed but not committed — the caller is responsible for the
        transaction boundary.

        Args:
            account_id: UUID of the account to update.
            settings: Validated :class:`AccountSettings` to persist.
        """
        updates: dict[str, Any] = settings.model_dump(mode="json", exclude_unset=True)
        existing = await self._session.scalar(select(Account.settings).where(Account.id == account_id, Account.user_id == user_id))
        merged: dict[str, Any] = {**(existing or {}), **updates}
        stmt = sa_update(Account).where(Account.id == account_id, Account.user_id == user_id).values(settings=merged)
        await self._session.execute(stmt)
        await self._session.flush()

    async def set_settings_key(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        key: str,
        value: Any,
    ) -> None:
        """Atomically update a single key inside ``accounts.settings`` JSONB."""
        stmt = (
            sa_update(Account)
            .where(Account.id == account_id, Account.user_id == user_id)
            .values(settings=func.coalesce(Account.settings, text("'{}'::jsonb")).op("||")(bindparam("settings_patch", {key: value}, type_=JSONB)))
            .execution_options(synchronize_session=False)
        )
        await self._session.execute(stmt)
        await self._session.flush()

    async def upsert_property(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        key: str,
        encrypted_value: str,
    ) -> None:
        """Insert or update a single AccountProperty row.

        See :class:`~app.models.account_property.AccountProperty`.

        Uses a PostgreSQL ``INSERT ... ON CONFLICT DO UPDATE`` so this
        method is idempotent — calling it multiple times with the same key
        overwrites the stored value.  The session is not committed here;
        the caller (service layer) is responsible for committing.

        Args:
            account_id: UUID of the owning account.
            key: Property key identifier (e.g. ``"SCHWAB_APP_KEY"``).
            encrypted_value: Fernet-encrypted property value.
        """
        owner_check = await self._session.execute(
            select(Account.id).where(
                Account.id == account_id,
                Account.user_id == user_id,
            )
        )
        if owner_check.scalar_one_or_none() is None:
            return

        stmt = pg_insert(AccountProperty).values(
            account_id=account_id,
            key=key,
            value=encrypted_value,
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_account_properties_account_key",
            set_={"value": encrypted_value},
        )
        await self._session.execute(stmt)

    async def upsert_property_unscoped(
        self,
        account_id: uuid.UUID,
        key: str,
        encrypted_value: str,
    ) -> None:
        """Insert or update an AccountProperty row without user ownership checks."""
        stmt = pg_insert(AccountProperty).values(
            account_id=account_id,
            key=key,
            value=encrypted_value,
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_account_properties_account_key",
            set_={"value": encrypted_value},
        )
        await self._session.execute(stmt)

    async def delete_property(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
        key: str,
    ) -> None:
        """Delete an AccountProperty for an owned account and key."""
        row = await self._session.execute(
            select(AccountProperty)
            .join(Account, Account.id == AccountProperty.account_id)
            .where(
                AccountProperty.account_id == account_id,
                AccountProperty.key == key,
                Account.user_id == user_id,
            )
        )
        prop = row.scalar_one_or_none()
        if prop is not None:
            await self._session.delete(prop)

    async def delete_property_unscoped(
        self,
        account_id: uuid.UUID,
        key: str,
    ) -> None:
        """Delete an AccountProperty by account and key without ownership checks."""
        row = await self._session.execute(
            select(AccountProperty).where(
                AccountProperty.account_id == account_id,
                AccountProperty.key == key,
            )
        )
        prop = row.scalar_one_or_none()
        if prop is not None:
            await self._session.delete(prop)

    async def get_property_unscoped(
        self,
        account_id: uuid.UUID,
        key: str,
    ) -> AccountProperty | None:
        """Return one AccountProperty by account and key without ownership checks."""
        row = await self._session.execute(
            select(AccountProperty).where(
                AccountProperty.account_id == account_id,
                AccountProperty.key == key,
            )
        )
        return row.scalar_one_or_none()

    async def list_accounts_with_property_key_unscoped(
        self,
        key: str,
    ) -> list[Account]:
        """Return accounts that currently have a given AccountProperty key."""
        stmt = (
            select(Account)
            .options(selectinload(Account.properties))
            .join(AccountProperty, AccountProperty.account_id == Account.id)
            .where(AccountProperty.key == key)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_by_user_and_type(
        self,
        user_id: uuid.UUID,
        account_type: AccountType,
        *,
        for_update: bool = False,
    ) -> list[Account]:
        """Return the user's accounts of one type across all portfolios.

        Ordered active-first, then oldest first. Properties and portfolio are
        eagerly loaded. With ``for_update`` the account rows are locked until
        transaction end (including deactivated accounts).
        """
        stmt = (
            select(Account)
            .options(selectinload(Account.properties), selectinload(Account.portfolio))
            .where(Account.user_id == user_id, Account.type == account_type)
            .order_by(Account.is_active.desc(), Account.created_at.asc(), Account.id.asc())
            .execution_options(populate_existing=True)
        )
        if for_update:
            stmt = stmt.with_for_update(of=Account)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def has_trades_or_raw_transactions(self, account_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """Return whether the account already holds trades or raw broker transactions."""
        trade_exists = await self._session.scalar(select(exists().where(Trade.account_id == account_id, Trade.user_id == user_id)))
        if trade_exists:
            return True
        raw_exists = await self._session.scalar(select(exists().where(BrokerRawTransaction.account_id == account_id, BrokerRawTransaction.user_id == user_id)))
        return bool(raw_exists)

    async def delete(self, account: Account) -> None:
        """Delete an account from the database.

        The session is flushed but not committed.

        Args:
            account: The ORM instance to delete.
        """
        await self._session.delete(account)
        await self._session.flush()

    async def get_metrics(
        self,
        account_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> AccountMetrics:
        """Return aggregate cash flow metrics for the account.

        Cash transactions have been removed; this method always returns
        zero values for backward compatibility.

        Args:
            account_id: The account ID.
            user_id: The owner user ID (for scope).

        Returns:
            An AccountMetrics DTO with zeroed totals.
        """
        del account_id, user_id
        return AccountMetrics()
