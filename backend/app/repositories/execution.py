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

"""Repository for the ``logical_executions`` table."""

import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from inspect import isawaitable

from sqlalchemy import and_, delete, exists, func, inspect, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, lazyload

from app.core.constants import IMPORT_EXECUTIONS_BATCH_SIZE
from app.models.logical_execution import (
    EXECUTION_ORIGIN_IMPORTED,
    EXECUTION_ORIGIN_MANUAL,
    EXECUTION_ORIGIN_SPLIT,
    LogicalExecution,
)
from app.models.trade import AssetClass, Trade


@dataclass(frozen=True)
class ExecutionContractRef:
    execution_id: uuid.UUID
    symbol: str
    conid: str | None
    trade_id: uuid.UUID


@dataclass(frozen=True)
class TradeContractRef:
    trade_id: uuid.UUID
    symbol: str
    conid: str | None


@dataclass(frozen=True)
class SplitRoot:
    """Broker execution a split row descends from."""

    execution_id: uuid.UUID
    source_id: str | None
    quantity: Decimal
    pnl: Decimal | None


@dataclass(frozen=True)
class ProtectedSplitFamilies:
    """Split families in which a documented trade holds a share.

    Attributes:
        retained_ids: Rows the generic split cleanup must leave alone,
            including the soft-deleted root executions.
        root_by_execution_id: Root execution of every live row.
        holder_trade_ids: Documented trades that hold a share.
    """

    retained_ids: set[uuid.UUID] = field(default_factory=set)
    root_by_execution_id: dict[uuid.UUID, SplitRoot] = field(default_factory=dict)
    holder_trade_ids: set[uuid.UUID] = field(default_factory=set)


class ExecutionRepository:
    """Repository for logical_executions table."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize the repository.

        Args:
            session: The SQLAlchemy async session to use.
        """
        self.session = session

    async def list_by_trade_id(
        self,
        trade_id: uuid.UUID,
        include_deleted: bool = False,
    ) -> Sequence[LogicalExecution]:
        """Fetch executions belonging to a specific trade.

        Args:
            trade_id: The ID of the trade.
            include_deleted: When False (default), excludes soft-deleted executions.

        Returns:
            A sequence of execution models ordered by execution time.
        """
        stmt = select(LogicalExecution).where(LogicalExecution.trade_id == trade_id)
        if not include_deleted:
            stmt = stmt.where(LogicalExecution.deleted.is_(False))
        stmt = stmt.order_by(LogicalExecution.executed_at.asc())
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def list_by_trade_ids(
        self,
        trade_ids: Sequence[uuid.UUID],
        include_deleted: bool = False,
    ) -> dict[uuid.UUID, list[LogicalExecution]]:
        """Fetch executions for multiple trades in one query.

        Args:
            trade_ids: Trade IDs to fetch executions for.
            include_deleted: When False (default), excludes soft-deleted executions.

        Returns:
            Mapping ``trade_id -> ordered executions``. Trade IDs with no executions
            are omitted.
        """
        if not trade_ids:
            return {}

        stmt = select(LogicalExecution).where(LogicalExecution.trade_id.in_(trade_ids))
        if not include_deleted:
            stmt = stmt.where(LogicalExecution.deleted.is_(False))
        stmt = stmt.order_by(
            LogicalExecution.trade_id.asc(),
            LogicalExecution.executed_at.asc(),
            LogicalExecution.id.asc(),
        )
        result = await self.session.execute(stmt)

        scalars = result.scalars()
        if isawaitable(scalars):
            scalars = await scalars
        rows = scalars.all()
        if isawaitable(rows):
            rows = await rows

        grouped: dict[uuid.UUID, list[LogicalExecution]] = {}
        for execution in rows:
            if execution.trade_id is None:
                continue
            grouped.setdefault(execution.trade_id, []).append(execution)
        return grouped

    async def get_by_id(
        self,
        execution_id: uuid.UUID,
        user_id: uuid.UUID | None = None,
    ) -> LogicalExecution | None:
        """Fetch an execution by its primary key, optionally scoped to a user.

        Args:
            execution_id: The ID of the execution.
            user_id: When provided, restricts the lookup to this user's
                executions — returns None if the execution belongs to a
                different user.

        Returns:
            The execution model if found (and owned by user when specified),
            otherwise None.
        """
        stmt = select(LogicalExecution).where(LogicalExecution.id == execution_id)
        if user_id is not None:
            stmt = stmt.where(LogicalExecution.user_id == user_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_ids(self, execution_ids: list[uuid.UUID]) -> list[LogicalExecution]:
        """Fetch executions by primary keys.

        Args:
            execution_ids: Execution UUIDs to fetch.

        Returns:
            Matching execution rows.
        """
        if not execution_ids:
            return []
        result = await self.session.execute(select(LogicalExecution).where(LogicalExecution.id.in_(execution_ids)))
        return list(result.scalars().all())

    async def list_unlinked_by_source_ids_for_contracts(
        self,
        source_ids: Sequence[str],
        contracts: set[tuple[str, str | None]],
    ) -> list[LogicalExecution]:
        """Return unlinked non-deleted executions matching source IDs and contracts."""
        if not source_ids or not contracts:
            return []

        rows = await self.session.execute(
            select(LogicalExecution).where(
                LogicalExecution.source_id.in_(source_ids),
                LogicalExecution.trade_id.is_(None),
                LogicalExecution.deleted.is_(False),
            )
        )
        scalars = rows.scalars()
        if isawaitable(scalars):
            scalars = await scalars
        candidates = scalars.all()
        if isawaitable(candidates):
            candidates = await candidates
        candidates = list(candidates)
        return [ex for ex in candidates if (ex.symbol, ex.conid) in contracts]

    async def list_active_execution_contract_refs_by_trade_ids(
        self,
        trade_ids: Sequence[uuid.UUID],
    ) -> list[ExecutionContractRef]:
        """Return non-deleted execution IDs and their contract refs for trade IDs."""
        if not trade_ids:
            return []
        stmt = (
            select(
                LogicalExecution.id,
                LogicalExecution.symbol,
                LogicalExecution.conid,
                LogicalExecution.trade_id,
            )
            .where(
                LogicalExecution.trade_id.in_(trade_ids),
                LogicalExecution.deleted.is_(False),
            )
            .order_by(LogicalExecution.executed_at.asc(), LogicalExecution.id.asc())
        )
        result = await self.session.execute(stmt)
        refs: list[ExecutionContractRef] = []
        rows = result.all()
        if isawaitable(rows):
            rows = await rows
        for execution_id, symbol, conid, trade_id in rows:
            if trade_id is None:
                continue
            refs.append(
                ExecutionContractRef(
                    execution_id=execution_id,
                    symbol=symbol,
                    conid=conid,
                    trade_id=trade_id,
                )
            )
        return refs

    async def list_manual_standin_contract_refs_by_user_account(
        self,
        user_id: uuid.UUID,
        account_id: uuid.UUID,
    ) -> list[TradeContractRef]:
        """Return contracts held by trades with unresolved manual stand-in legs.

        A trade qualifies when it has:
        - at least one non-deleted manual leg with ``source_id IS NULL``, and
        - at least one non-deleted non-manual leg.

        The returned rows are contract refs (symbol/conid) plus owning trade_id,
        scoped to the given user/account.
        """
        base_leg = aliased(LogicalExecution)
        manual_leg = aliased(LogicalExecution)
        non_manual_leg = aliased(LogicalExecution)

        has_unlinked_manual = exists(
            select(1).where(
                manual_leg.trade_id == base_leg.trade_id,
                manual_leg.deleted.is_(False),
                manual_leg.origin == EXECUTION_ORIGIN_MANUAL,
                manual_leg.source_id.is_(None),
            )
        )
        has_non_manual = exists(
            select(1).where(
                non_manual_leg.trade_id == base_leg.trade_id,
                non_manual_leg.deleted.is_(False),
                non_manual_leg.origin != EXECUTION_ORIGIN_MANUAL,
            )
        )

        stmt = (
            select(
                base_leg.trade_id,
                base_leg.symbol,
                base_leg.conid,
            )
            .where(
                base_leg.user_id == user_id,
                base_leg.account_id == account_id,
                base_leg.deleted.is_(False),
                base_leg.trade_id.is_not(None),
                has_unlinked_manual,
                has_non_manual,
            )
            .distinct()
        )

        result = await self.session.execute(stmt)
        rows = result.all()
        if isawaitable(rows):
            rows = await rows

        refs: list[TradeContractRef] = []
        for trade_id, symbol, conid in rows:
            if trade_id is None:
                continue
            refs.append(
                TradeContractRef(
                    trade_id=trade_id,
                    symbol=symbol,
                    conid=conid,
                )
            )
        return refs

    async def has_absorbable_unlinked_execution_for_open_protected_trades(
        self,
        user_id: uuid.UUID,
        account_id: uuid.UUID,
    ) -> bool:
        """Check whether an open protected trade has a closing leg waiting to be absorbed.

        Answers a single question for the import pipeline: is there pending
        reconciliation work that only a projection rebuild can perform?

        True when the account holds a non-deleted, unlinked execution
        (``trade_id IS NULL``) on the same contract as a metadata-protected
        trade that is still open. That is exactly the state left behind by an
        import that ran before open protected trades became closeable — the
        broker's closing leg exists in ``logical_executions`` but was never
        linked, so the position stays open forever unless a rebuild runs.

        Contracts held by a trade with an unresolved manual stand-in leg are
        excluded: the aggregator deliberately suppresses orphan lots there, so
        their unlinked execution can never be absorbed and would otherwise
        trigger a rebuild on every single import.

        Args:
            user_id: Owning user UUID.
            account_id: Account UUID to inspect.

        Returns:
            True when at least one absorbable unlinked execution exists.
        """
        protected_leg = aliased(LogicalExecution)
        unlinked = aliased(LogicalExecution)
        manual_leg = aliased(LogicalExecution)

        has_unresolved_manual_standin = exists(
            select(1).where(
                manual_leg.trade_id == protected_leg.trade_id,
                manual_leg.deleted.is_(False),
                manual_leg.origin == EXECUTION_ORIGIN_MANUAL,
                manual_leg.source_id.is_(None),
            )
        )

        stmt = (
            select(unlinked.id)
            .select_from(protected_leg)
            .join(Trade, Trade.id == protected_leg.trade_id)
            .join(
                unlinked,
                and_(
                    unlinked.user_id == protected_leg.user_id,
                    unlinked.account_id == protected_leg.account_id,
                    unlinked.symbol == protected_leg.symbol,
                    unlinked.conid.is_not_distinct_from(protected_leg.conid),
                ),
            )
            .where(
                protected_leg.user_id == user_id,
                protected_leg.account_id == account_id,
                protected_leg.deleted.is_(False),
                Trade.is_manually_edited.is_(True),
                Trade.closed_at.is_(None),
                unlinked.trade_id.is_(None),
                unlinked.deleted.is_(False),
                ~has_unresolved_manual_standin,
            )
            .limit(1)
        )
        result = await self.session.execute(stmt)
        scalar = result.scalar_one_or_none()
        if isawaitable(scalar):
            scalar = await scalar
        return scalar is not None

    async def has_unlinked_for_trade_contracts(self, trade_id: uuid.UUID) -> bool:
        """Check whether unlinked non-deleted executions match this trade's contracts."""
        linked = aliased(LogicalExecution)
        unlinked = aliased(LogicalExecution)

        stmt = (
            select(unlinked.id)
            .select_from(linked)
            .join(
                unlinked,
                unlinked.user_id == linked.user_id,
            )
            .where(
                linked.trade_id == trade_id,
                linked.deleted.is_(False),
                unlinked.trade_id.is_(None),
                unlinked.deleted.is_(False),
                unlinked.symbol == linked.symbol,
                unlinked.conid == linked.conid,
            )
            .limit(1)
        )
        result = await self.session.execute(stmt)
        scalar = result.scalar_one_or_none()
        if isawaitable(scalar):
            scalar = await scalar
        return scalar is not None

    async def list_active_outside_trade(
        self,
        *,
        user_id: uuid.UUID,
        account_id: uuid.UUID | None,
        symbol: str,
        trade_id: uuid.UUID,
        same_contract_as: Sequence[LogicalExecution],
    ) -> list[LogicalExecution]:
        """Return active executions outside a trade that may hold a contract of the given legs.

        An active symbol can have thousands of executions, so the query narrows them
        by ``conid``, strike and asset class. The caller compares the full contract.
        The broker payloads of the executions are not loaded. An execution in a trade
        of another account is left out: a token may not be allowed to know that trade.
        """
        conids = {leg.conid for leg in same_contract_as if leg.conid}
        strikes = {leg.strike for leg in same_contract_as if leg.strike is not None}
        asset_classes = {leg.asset_class for leg in same_contract_as if leg.asset_class != AssetClass.OPTION}
        stmt = (
            select(LogicalExecution)
            .where(
                LogicalExecution.user_id == user_id,
                LogicalExecution.account_id == account_id if account_id is not None else LogicalExecution.account_id.is_(None),
                LogicalExecution.symbol == symbol,
                LogicalExecution.deleted.is_(False),
                or_(
                    LogicalExecution.trade_id.is_(None),
                    exists().where(
                        Trade.id == LogicalExecution.trade_id,
                        Trade.id != trade_id,
                        Trade.account_id == account_id if account_id is not None else Trade.account_id.is_(None),
                    ),
                ),
                or_(
                    LogicalExecution.conid.in_(conids),
                    LogicalExecution.strike.in_(strikes),
                    LogicalExecution.asset_class.in_(asset_classes),
                ),
            )
            .options(lazyload(LogicalExecution.raw_transactions))
            .order_by(LogicalExecution.executed_at.asc(), LogicalExecution.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_trade_id(self, execution_id: uuid.UUID, user_id: uuid.UUID) -> uuid.UUID | None:
        """Return the trade of an owned execution without loading the execution into the session."""
        stmt = select(LogicalExecution.trade_id).where(LogicalExecution.id == execution_id, LogicalExecution.user_id == user_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_ordered_execution_ids_by_trade_ids(
        self,
        trade_ids: Sequence[uuid.UUID],
    ) -> dict[uuid.UUID, list[uuid.UUID]]:
        """Return each trade's non-deleted execution IDs in chronological order.

        Used to derive a trade's stable "anchor execution" — its earliest
        (``executed_at``, tie-broken by execution ``id``) non-deleted leg,
        i.e. ``result[trade_id][0]`` — and, more generally, to walk a
        trade's leg history in order. See D9/D10 in the
        ``execution-metadata-protection-hardening`` OpenSpec change.

        Args:
            trade_ids: Trade UUIDs to resolve.

        Returns:
            Mapping of ``trade_id`` to its ordered list of execution IDs
            (chronologically first to last). Trades with no non-deleted
            executions are omitted.
        """
        if not trade_ids:
            return {}
        stmt = (
            select(LogicalExecution.trade_id, LogicalExecution.id)
            .where(LogicalExecution.trade_id.in_(trade_ids), LogicalExecution.deleted.is_(False))
            .order_by(LogicalExecution.trade_id, LogicalExecution.executed_at.asc(), LogicalExecution.id.asc())
        )
        result = await self.session.execute(stmt)
        ordered: dict[uuid.UUID, list[uuid.UUID]] = {}
        for trade_id, execution_id in result.all():
            if trade_id is None:  # pragma: no cover — excluded by the WHERE clause
                continue
            ordered.setdefault(trade_id, []).append(execution_id)
        return ordered

    async def list_by_user(
        self,
        user_id: uuid.UUID,
        account_id: uuid.UUID | None = None,
        origin: str | None = None,
        include_deleted: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[LogicalExecution]:
        """Return executions for a user with optional filters.

        Args:
            user_id: Owning user UUID.
            account_id: Optional account UUID filter.
            origin: Optional origin filter (imported|manual|merged|split).
            include_deleted: When False (default), excludes soft-deleted executions.
            limit: Optional max row count.
            offset: Number of rows to skip before reading.

        Returns:
            Matching executions ordered by execution time.
        """
        stmt = select(LogicalExecution).where(LogicalExecution.user_id == user_id)
        if account_id is not None:
            stmt = stmt.where(LogicalExecution.account_id == account_id)
        if origin is not None:
            stmt = stmt.where(LogicalExecution.origin == origin)
        if not include_deleted:
            stmt = stmt.where(LogicalExecution.deleted.is_(False))
        stmt = stmt.order_by(
            LogicalExecution.executed_at.asc(),
            LogicalExecution.source_id.asc().nulls_last(),  # Broker-native tie-breaker
            LogicalExecution.id.asc(),  # UUID fallback for pagination stability
        )
        if offset > 0:
            stmt = stmt.offset(offset)
        if limit is not None:
            stmt = stmt.limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def create(self, **kwargs: object) -> LogicalExecution:
        """Create a new execution record.

        Args:
            **kwargs: Field values for the new execution.

        Returns:
            The newly created and flushed execution model.
        """
        execution = LogicalExecution(**kwargs)
        self.session.add(execution)
        await self.session.flush()
        return execution

    async def update(self, execution: LogicalExecution, **kwargs: object) -> LogicalExecution:
        """Update an existing execution record in-place.

        Args:
            execution: The model instance to update.
            **kwargs: The fields and values to update.

        Returns:
            The updated execution model.
        """
        for key, value in kwargs.items():
            if hasattr(execution, key):
                setattr(execution, key, value)

        await self.session.flush()
        return execution

    async def soft_delete(self, execution_id: uuid.UUID) -> bool:
        """Soft-delete an execution by setting deleted=True.

        Args:
            execution_id: The ID of the execution to soft-delete.

        Returns:
            True if the execution was found and soft-deleted, False otherwise.
        """
        stmt = update(LogicalExecution).where(LogicalExecution.id == execution_id).values(deleted=True)
        result = await self.session.execute(stmt)
        await self.session.flush()
        return bool(getattr(result, "rowcount", 0) > 0)

    async def restore(self, execution_id: uuid.UUID) -> bool:
        """Restore a soft-deleted execution by setting deleted=False.

        Args:
            execution_id: The ID of the execution to restore.

        Returns:
            True if the execution was found and restored, False otherwise.
        """
        stmt = update(LogicalExecution).where(LogicalExecution.id == execution_id).values(deleted=False)
        result = await self.session.execute(stmt)
        await self.session.flush()
        return bool(getattr(result, "rowcount", 0) > 0)

    async def delete(self, execution_id: uuid.UUID) -> bool:
        """Hard-delete an execution by ID (manual executions, or an
        ``imported`` execution's explicit "reset to broker state").

        Args:
            execution_id: The ID of the execution to delete.

        Returns:
            True if an execution was deleted, False if it was not found.
        """
        stmt = delete(LogicalExecution).where(LogicalExecution.id == execution_id)
        result = await self.session.execute(stmt)
        await self.session.flush()
        return bool(getattr(result, "rowcount", 0) > 0)

    async def reassign_to_trade(self, execution_ids: list[uuid.UUID], trade_id: uuid.UUID | None) -> int:
        """Update the trade_id for multiple executions simultaneously.

        Useful for merges and splits.

        Args:
            execution_ids: List of execution IDs to reassign.
            trade_id: The target trade ID, or None to detach.

        Returns:
            The number of executions updated.
        """
        if not execution_ids:
            return 0

        stmt = update(LogicalExecution).where(LogicalExecution.id.in_(execution_ids)).values(trade_id=trade_id)
        result = await self.session.execute(stmt)
        await self.session.flush()
        # Expire any session-cached execution instances so that subsequent
        # queries for the new trade_id see the updated data.
        # The id comes from the identity key, because an instance expired by an
        # earlier call cannot load its attributes here.
        for instance in list(self.session.identity_map.values()):
            if isinstance(instance, LogicalExecution) and (inspect(instance).identity or (None,))[0] in execution_ids:
                self.session.expire(instance)
        return int(getattr(result, "rowcount", 0))

    async def update_trade_id(self, execution_id: uuid.UUID, trade_id: uuid.UUID) -> bool:
        """Update trade_id for a single execution (used in split-aware linking).

        Args:
            execution_id: The ID of the execution to update.
            trade_id: The target trade ID to assign.

        Returns:
            True if the execution was found and updated, False otherwise.
        """
        stmt = update(LogicalExecution).where(LogicalExecution.id == execution_id).values(trade_id=trade_id)
        result = await self.session.execute(stmt)
        await self.session.flush()
        return bool(getattr(result, "rowcount", 0) > 0)

    async def mark_user_modified_for_trade(self, trade_id: uuid.UUID) -> int:
        """Mark all non-deleted executions for a trade as user-modified.

        Args:
            trade_id: Trade UUID whose active executions should be protected.

        Returns:
            Number of execution rows updated.
        """
        stmt = (
            update(LogicalExecution)
            .where(
                LogicalExecution.trade_id == trade_id,
                LogicalExecution.deleted.is_(False),
            )
            .values(user_modified=True)
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return int(getattr(result, "rowcount", 0))

    async def get_by_parent_id(self, parent_id: uuid.UUID) -> list[LogicalExecution]:
        """Query split children by their parent_id (used in split-aware linking).

        Args:
            parent_id: The parent execution ID to find children for.

        Returns:
            List of child executions with the specified parent_id.
        """
        stmt = select(LogicalExecution).where(LogicalExecution.parent_id == parent_id).order_by(LogicalExecution.executed_at.asc())
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_source_id(
        self,
        source_id: str,
        exclude_execution_id: uuid.UUID | None = None,
    ) -> LogicalExecution | None:
        """Find a logical execution referencing a broker raw transaction.

        Used by the manual-link flow to enforce the 1:1 raw-to-logical link:
        a BRT already referenced by another execution's ``source_id`` cannot
        be linked again (the endpoint surfaces this as 409 Conflict).

        Args:
            source_id: The ``BrokerRawTransaction`` primary key to look up.
            exclude_execution_id: Optional execution ID to ignore (the row
                currently being linked).

        Returns:
            The referencing execution, or ``None`` when unlinked.
        """
        stmt = select(LogicalExecution).where(LogicalExecution.source_id == source_id)
        if exclude_execution_id is not None:
            stmt = stmt.where(LogicalExecution.id != exclude_execution_id)
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def find_orphaned_children(self, user_id: uuid.UUID, account_id: uuid.UUID) -> list[LogicalExecution]:
        """Find execution children with trade_id=NULL after import (cleanup helper).

        Args:
            user_id: Owning user UUID.
            account_id: Account UUID to search within.

        Returns:
            List of orphaned child executions that need trade assignment.
        """
        stmt = (
            select(LogicalExecution)
            .where(
                LogicalExecution.user_id == user_id,
                LogicalExecution.account_id == account_id,
                LogicalExecution.origin == EXECUTION_ORIGIN_SPLIT,
                LogicalExecution.trade_id.is_(None),
                LogicalExecution.deleted.is_(False),
            )
            .order_by(LogicalExecution.executed_at.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def bulk_update_trade_ids(self, execution_trade_pairs: list[tuple[uuid.UUID, uuid.UUID]]) -> int:
        """Bulk update trade_ids for multiple executions for performance.

        Args:
            execution_trade_pairs: List of (execution_id, trade_id) tuples.

        Returns:
            Total number of executions updated.
        """
        if not execution_trade_pairs:
            return 0

        total_updated = 0

        # Group by trade_id to minimize the number of queries
        trade_groups: dict[uuid.UUID, list[uuid.UUID]] = {}
        for execution_id, trade_id in execution_trade_pairs:
            if trade_id not in trade_groups:
                trade_groups[trade_id] = []
            trade_groups[trade_id].append(execution_id)

        # Execute updates in batched chunks per trade_id.
        for trade_id, execution_ids in trade_groups.items():
            for execution_id_batch in self.iter_batches(execution_ids):
                stmt = update(LogicalExecution).where(LogicalExecution.id.in_(execution_id_batch)).values(trade_id=trade_id)
                result = await self.session.execute(stmt)
                total_updated += getattr(result, "rowcount", 0)

        await self.session.flush()

        # Expire cached instances
        all_execution_ids = [pair[0] for pair in execution_trade_pairs]
        for instance in list(self.session.identity_map.values()):
            if isinstance(instance, LogicalExecution) and instance.id in all_execution_ids:
                self.session.expire(instance)

        return total_updated

    async def consolidate_protected_split_families(
        self,
        user_id: uuid.UUID,
        account_id: uuid.UUID,
        protected_trade_ids: set[uuid.UUID],
        override: bool = False,
    ) -> ProtectedSplitFamilies:
        """Keep the shares of documented trades and merge the rest of each family.

        A family is an execution that was split plus all rows descending from
        it. When a documented trade holds a live row of a family, that row is
        kept, all other split rows are replaced by one remainder row and the
        root execution stays soft-deleted. The live rows of the family then
        sum to the root quantity, however often an import runs.

        Args:
            user_id: Owning user UUID.
            account_id: Account UUID whose families are consolidated.
            protected_trade_ids: Documented trades of the account.
            override: When True, ``user_modified`` rows outside documented
                trades are merged into the remainder as well.

        Returns:
            The protected families, empty when no documented trade holds a
            split row.
        """
        families = ProtectedSplitFamilies()
        if not protected_trade_ids:
            return families

        stmt = select(LogicalExecution).where(
            LogicalExecution.user_id == user_id,
            LogicalExecution.account_id == account_id,
            LogicalExecution.origin == EXECUTION_ORIGIN_SPLIT,
            LogicalExecution.parent_id.is_not(None),
        )
        split_rows = list((await self.session.execute(stmt)).scalars().all())
        parent_by_id = {row.id: row.parent_id for row in split_rows}
        members_by_root: dict[uuid.UUID, list[LogicalExecution]] = {}
        for row in split_rows:
            root_id = row.id
            while (parent_id := parent_by_id.get(root_id)) is not None:
                root_id = parent_id
            members_by_root.setdefault(root_id, []).append(row)

        for root_id, members in members_by_root.items():
            live = [row for row in members if not row.deleted]
            holder_ids = {row.trade_id for row in live if row.trade_id in protected_trade_ids}
            if not holder_ids:
                continue
            root = await self.session.get(LogicalExecution, root_id)
            if root is None:
                continue
            kept = [row for row in live if row.trade_id in holder_ids or (row.user_modified and not override)]
            kept_ids = {row.id for row in kept}
            for row in kept:
                row.parent_id = root_id
            await self.session.flush()

            obsolete_ids = [row.id for row in members if row.id not in kept_ids]
            for obsolete_batch in self.iter_batches(obsolete_ids):
                await self.session.execute(delete(LogicalExecution).where(LogicalExecution.id.in_(obsolete_batch)))

            replaced = [row for row in live if row.id not in kept_ids]
            closing_part_left = not root.is_mixed_execution or await self._has_closing_part_left(kept, replaced)
            remainder = await self._create_split_remainder(root, kept, closing_part_left=closing_part_left)
            root_ref = SplitRoot(execution_id=root_id, source_id=root.source_id, quantity=root.quantity, pnl=root.pnl)
            for row in [*kept, remainder] if remainder is not None else kept:
                families.root_by_execution_id[row.id] = root_ref
            families.holder_trade_ids.update(trade_id for trade_id in holder_ids if trade_id is not None)
            families.retained_ids.add(root_id)

        families.retained_ids.update(families.root_by_execution_id)
        await self.session.flush()
        return families

    async def _has_closing_part_left(self, kept: list[LogicalExecution], replaced: list[LogicalExecution]) -> bool:
        """Return whether the replaced rows of a position flip still close a trade.

        A flip closes one or more trades and opens an opposite one. A row
        closes its trade when both have opposite directions.
        """
        trade_ids = {row.trade_id for row in [*kept, *replaced] if row.trade_id is not None}
        result = await self.session.execute(select(Trade.id, Trade.direction).where(Trade.id.in_(trade_ids)))
        direction_by_trade_id = {trade_id: direction for trade_id, direction in result.all()}

        def closes(row: LogicalExecution) -> bool:
            return row.trade_id in direction_by_trade_id and direction_by_trade_id[row.trade_id] != row.direction

        return any(closes(row) for row in replaced) or not any(closes(row) for row in kept)

    async def _create_split_remainder(
        self,
        root: LogicalExecution,
        kept: list[LogicalExecution],
        *,
        closing_part_left: bool,
    ) -> LogicalExecution | None:
        """Create the unassigned row for the part of *root* not covered by *kept*.

        The aggregator reads a P&L value as "this execution closes a position"
        and computes the P&L itself. A remainder that only opens the new
        position of a flip must therefore not carry one.
        """
        quantity = root.quantity - sum((row.quantity for row in kept), Decimal("0"))
        if quantity <= 0:
            return None
        pnl = root.pnl * quantity / root.quantity if root.pnl is not None and closing_part_left else None
        # An edited share can carry more commission than the broker reported. The rest
        # must then not change its sign: charges are positive, credits negative.
        commission = root.commission - sum((row.commission for row in kept), Decimal("0"))
        commission = max(commission, Decimal("0")) if root.commission >= 0 else min(commission, Decimal("0"))
        return await self.create(
            user_id=root.user_id,
            account_id=root.account_id,
            symbol=root.symbol,
            conid=root.conid,
            asset_class=root.asset_class,
            direction=root.direction,
            quantity=quantity,
            price=root.price,
            commission=commission,
            executed_at=root.executed_at,
            pnl=pnl,
            currency=root.currency,
            multiplier=root.multiplier,
            origin=EXECUTION_ORIGIN_SPLIT,
            is_mixed_execution=root.is_mixed_execution,
            parent_id=root.id,
            trade_id=None,
            strike=root.strike,
            expiry=root.expiry,
            option_type=root.option_type,
            open_close=root.open_close,
        )

    async def list_ids_in_broker_order(self, user_id: uuid.UUID, account_id: uuid.UUID) -> list[uuid.UUID]:
        """Return live execution IDs in the order the broker executed them.

        Split rows have no ``source_id`` and take the position of their root
        execution. Within one split family unassigned rows come first, because
        the shares held by an open trade are what is left of the position.

        Args:
            user_id: Owning user UUID.
            account_id: Account UUID to read.

        Returns:
            Ordered execution IDs.
        """
        root = aliased(LogicalExecution)
        stmt = (
            select(LogicalExecution.id)
            .outerjoin(root, LogicalExecution.parent_id == root.id)
            .where(
                LogicalExecution.user_id == user_id,
                LogicalExecution.account_id == account_id,
                LogicalExecution.deleted.is_(False),
            )
            .order_by(
                LogicalExecution.executed_at.asc(),
                func.coalesce(LogicalExecution.source_id, root.source_id).asc().nulls_last(),
                and_(LogicalExecution.parent_id.is_not(None), LogicalExecution.trade_id.is_not(None)).asc(),
                LogicalExecution.id.asc(),
            )
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def delete_split_children_for_account(
        self,
        user_id: uuid.UUID,
        account_id: uuid.UUID,
        override: bool = False,
        retained_ids: set[uuid.UUID] | None = None,
    ) -> int:
        """Hard-delete all split-child executions for a user+account.

        Split children (``origin='split'``) are derivative rows created by
        the import backfill step.  They are recreated from scratch on every
        re-import and must be purged before re-aggregation to prevent
        double-counting.

        Execution-overwrite-protection: rows with ``user_modified=True``
        are preserved unless ``override`` is True (driven by the import
        ``overwrite_manually_edited`` flag).

        Args:
            user_id: Owning user UUID.
            account_id: Account UUID whose split children are deleted.
            override: When True, also delete ``user_modified=True`` rows.
            retained_ids: Rows of protected split families to leave alone.

        Returns:
            Number of rows deleted.
        """
        stmt = delete(LogicalExecution).where(
            LogicalExecution.user_id == user_id,
            LogicalExecution.account_id == account_id,
            LogicalExecution.origin == EXECUTION_ORIGIN_SPLIT,
        )
        if not override:
            stmt = stmt.where(LogicalExecution.user_modified.is_(False))
        if retained_ids:
            stmt = stmt.where(LogicalExecution.id.not_in(retained_ids))
        result = await self.session.execute(stmt)
        await self.session.flush()
        return int(getattr(result, "rowcount", 0))

    async def restore_split_parents_for_account(
        self,
        user_id: uuid.UUID,
        account_id: uuid.UUID,
        override: bool = False,
        retained_ids: set[uuid.UUID] | None = None,
    ) -> int:
        """Restore soft-deleted imported parent executions for a user+account.

        When an ``imported`` execution is split into children, the original row
        is soft-deleted (``deleted=True``) and replaced by ``split`` children.
        After purging the split children (e.g. before a full re-aggregation),
        the soft-deleted parents must be restored so the base execution layer
        is complete for the FIFO pass.

        Execution-overwrite-protection: a parent whose surviving split children
        include any ``user_modified=True`` row is NOT restored (the user's edit
        keeps its place in the projection) unless ``override`` is True.

        Args:
            user_id: Owning user UUID.
            account_id: Account UUID whose soft-deleted parents are restored.
            override: When True, restore parents even when a surviving split
                child is ``user_modified=True``.
            retained_ids: Rows of protected split families to leave alone.

        Returns:
            Number of rows restored.
        """
        child = aliased(LogicalExecution)
        protected_child_exists = exists(
            select(child.id).where(
                child.parent_id == LogicalExecution.id,
                child.origin == EXECUTION_ORIGIN_SPLIT,
                child.user_modified.is_(True),
                child.deleted.is_(False),
            )
        )
        stmt = (
            update(LogicalExecution)
            .where(
                LogicalExecution.user_id == user_id,
                LogicalExecution.account_id == account_id,
                LogicalExecution.origin == EXECUTION_ORIGIN_IMPORTED,
                LogicalExecution.deleted.is_(True),
            )
            .values(deleted=False, trade_id=None)
        )
        if not override:
            stmt = stmt.where(~protected_child_exists)
        if retained_ids:
            stmt = stmt.where(LogicalExecution.id.not_in(retained_ids))
        result = await self.session.execute(stmt)
        await self.session.flush()
        return int(getattr(result, "rowcount", 0))

    async def delete_all_for_account(self, user_id: uuid.UUID, account_id: uuid.UUID) -> int:
        """Hard-delete all executions for a user+account (used in fresh-start).

        Args:
            user_id: Owning user UUID.
            account_id: Account UUID whose executions are deleted.

        Returns:
            Number of rows deleted.
        """
        stmt = delete(LogicalExecution).where(
            LogicalExecution.user_id == user_id,
            LogicalExecution.account_id == account_id,
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return int(getattr(result, "rowcount", 0))

    @staticmethod
    def iter_batches(
        execution_ids: Sequence[uuid.UUID],
        batch_size: int = IMPORT_EXECUTIONS_BATCH_SIZE,
    ) -> Iterator[list[uuid.UUID]]:
        """Yield execution IDs in fixed-size batches.

        Args:
            execution_ids: Execution UUIDs to process.
            batch_size: Maximum IDs per batch.

        Yields:
            Lists of execution UUIDs with size ``<= batch_size``.
        """
        if batch_size <= 0:
            raise ValueError("batch_size must be > 0")
        for offset in range(0, len(execution_ids), batch_size):
            yield list(execution_ids[offset : offset + batch_size])


# Expose origin constants for callers that just need the string values
__all__ = [
    "ExecutionRepository",
    "EXECUTION_ORIGIN_IMPORTED",
    "EXECUTION_ORIGIN_MANUAL",
]
