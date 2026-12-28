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

"""Previewed and confirmed changes to trades, used by the trade editing MCP tools."""

import hashlib
import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.account_limit import account_limit_lifted
from app.core.exceptions import ExecutionNotFoundError, TradeNotFoundError, TradeValidationError
from app.models.logical_execution import EXECUTION_ORIGIN_MANUAL, EXECUTION_ORIGIN_SPLIT, LogicalExecution
from app.models.trade import Direction, Trade
from app.repositories.account_repository import AccountRepository
from app.repositories.execution import ExecutionRepository
from app.repositories.trade_repository import TradeRepository
from app.schemas.execution import LogicalExecutionUpdate
from app.schemas.trade_edit import LEG_FIELDS, CloseTradeParams, ClosingPrice, EditTradeLegParams
from app.services.audit_service import AuditEventService, generate_request_id
from app.services.cache_service import CacheService
from app.services.corporate_action_service import CorporateActionService
from app.services.execution import ExecutionService
from app.services.trade_service import TradeService
from app.utils.open_contracts import ContractPosition, contract_positions, identify_contracts, leg_order, match_positions
from app.utils.split_adjust import execution_effective_date

logger = logging.getLogger(__name__)

_MCP_PATH = "/mcp"

_PNL_PRECISION = Decimal("0.00000001")


@dataclass(frozen=True)
class _EditResult:
    before: dict[str, Any]
    after: dict[str, Any]
    warnings: list[str]
    journal: str | None


class TradeEditService:
    """Runs each edit in a savepoint, so that a preview is the real edit rolled back."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._trade_repo = TradeRepository(session)
        self._exec_repo = ExecutionRepository(session)
        self._account_repo = AccountRepository(session)
        self._trade_service = TradeService(session)
        self._execution_service = ExecutionService(session)
        self._corporate_actions = CorporateActionService(session)
        self._cache = CacheService()
        self._audit = AuditEventService()

    # ── Checks against the account limit of the token ────────────────────────

    async def check_trades(self, trade_ids: Sequence[uuid.UUID], user_id: uuid.UUID) -> None:
        """Raise ``TradeNotFoundError`` for the first trade that the session does not show."""
        visible = await self._trade_repo.list_owned_ids(trade_ids, user_id)
        for trade_id in trade_ids:
            if trade_id not in visible:
                raise TradeNotFoundError(f"Trade {trade_id} not found.")

    async def check_leg(self, leg_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Raise ``ExecutionNotFoundError`` if the session does not show the trade of the leg.

        The account of the leg does not count: it may be missing, and must not
        open the way to a trade outside the limit.
        """
        with account_limit_lifted(self._session):
            trade_id = await self._exec_repo.get_trade_id(leg_id, user_id)
        if trade_id is None or not await self._trade_repo.list_owned_ids([trade_id], user_id):
            raise ExecutionNotFoundError(f"Leg {leg_id} not found.")

    # ── Tools ────────────────────────────────────────────────────────────────

    async def get_trade_legs(self, trade_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, Any]:
        """Return a trade with its legs, open contracts, and executions of the same contracts without a trade."""
        trade = await self._get_trade(trade_id, user_id)
        legs = await self._exec_repo.list_by_trade_id(trade.id)
        answer: dict[str, Any] = {
            "trade": _trade_view(trade),
            "legs": _leg_views(trade, legs),
            "open_contracts": [],
            "unlinked_executions": [],
            "not_closable_reason": None,
        }
        try:
            positions = _positions(trade, legs)
        except ValueError as exc:
            answer["not_closable_reason"] = str(exc)
            return answer

        open_positions = _open(positions)
        answer["open_contracts"] = [_open_contract_view(position) for position in open_positions.values()]
        others = await self._list_other_legs(trade, positions, user_id)
        answer["unlinked_executions"] = [
            _leg_view(leg, contract)
            for leg, contract in zip(others, match_positions(positions, others), strict=True)
            if leg.trade_id is None and contract is not None
        ]
        try:
            await self._check_closable(trade, positions, user_id, closed_at=datetime.now(UTC))
        except TradeValidationError as exc:
            answer["not_closable_reason"] = str(exc)
        return answer

    async def close_trade(self, params: CloseTradeParams, user_id: uuid.UUID, token_id: uuid.UUID) -> dict[str, Any]:
        """Take in closing trades and book out every contract that is still open."""
        account_id = await self._trade_repo.get_account_id(params.trade_id, user_id)
        await self._lock_account(account_id, user_id)

        async def edit() -> _EditResult:
            return await self._close(await self._get_trade(params.trade_id, user_id), params, user_id)

        answer = await self._preview_or_apply(edit, params.confirm)
        if answer["applied"]:
            await self._finish(
                action="trade.closed",
                resource_type="trade",
                resource_id=params.trade_id,
                trade_id=params.trade_id,
                account_id=account_id,
                user_id=user_id,
                token_id=token_id,
            )
        return answer

    async def edit_trade_leg(self, params: EditTradeLegParams, user_id: uuid.UUID, token_id: uuid.UUID) -> dict[str, Any]:
        """Change one leg and recompute its trade."""
        # The account of the trade: the leg may have none, and an import locks the account of the trade.
        trade_id = await self._exec_repo.get_trade_id(params.leg_id, user_id)
        account_id = await self._trade_repo.get_account_id(trade_id, user_id) if trade_id is not None else None
        await self._lock_account(account_id, user_id)

        async def edit() -> _EditResult:
            leg = await self._exec_repo.get_by_id(params.leg_id, user_id)
            if leg is None or leg.deleted or leg.trade_id is None:
                raise ExecutionNotFoundError(f"Leg {params.leg_id} not found.")
            return await self._edit_leg(await self._get_trade(leg.trade_id, user_id), leg, params, user_id)

        answer = await self._preview_or_apply(edit, params.confirm)
        if answer["applied"]:
            await self._finish(
                action="execution.updated",
                resource_type="execution",
                resource_id=params.leg_id,
                trade_id=uuid.UUID(answer["after"]["id"]),
                account_id=account_id,
                user_id=user_id,
                token_id=token_id,
            )
        return answer

    # ── Shared steps ─────────────────────────────────────────────────────────

    async def _get_trade(self, trade_id: uuid.UUID, user_id: uuid.UUID) -> Trade:
        trade = await self._trade_repo.get_by_id(trade_id, user_id)
        if trade is None:
            raise TradeNotFoundError(f"Trade {trade_id} not found.")
        return trade

    async def _lock_account(self, account_id: uuid.UUID | None, user_id: uuid.UUID) -> None:
        """Wait for a running import of the account. Trades and legs must be loaded after this."""
        if account_id is not None:
            await self._account_repo.lock_by_id(account_id, user_id, None)

    async def _preview_or_apply(self, edit: Callable[[], Awaitable[_EditResult]], confirm: str | None) -> dict[str, Any]:
        savepoint = await self._session.begin_nested()
        try:
            result = await edit()
            code = _confirmation_code(result)
            applied = confirm == code
            if applied:
                await savepoint.commit()
            else:
                await savepoint.rollback()
        except Exception:
            if savepoint.is_active:
                await savepoint.rollback()
            raise

        if applied:
            message = "The change was stored."
        elif confirm is None:
            message = "Preview only, nothing was stored. Repeat the call with this confirm code to store it."
        else:
            message = "Nothing was stored: the confirm code does not belong to this result. Check the new preview."
        return {
            "applied": applied,
            "message": message,
            "before": result.before,
            "after": result.after,
            "warnings": result.warnings,
            "confirm": None if applied else code,
        }

    async def _finish(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: uuid.UUID,
        trade_id: uuid.UUID,
        account_id: uuid.UUID | None,
        user_id: uuid.UUID,
        token_id: uuid.UUID,
    ) -> None:
        self._audit.create_audit_event(
            action=action,
            user_id=user_id,
            email=None,
            resource_type=resource_type,
            resource_id=resource_id,
            ip_address=None,
            user_agent="mcp",
            request_id=generate_request_id(),
            status_code=200,
            method="POST",
            path=_MCP_PATH,
            metadata={"user_id": str(user_id), "trade_id": str(trade_id), "token_id": str(token_id)},
        )
        if account_id is not None:
            account = await self._account_repo.get_by_id(account_id, user_id)
            if account is not None and account.portfolio_id is not None:
                try:
                    await self._cache.invalidate_portfolio(account.portfolio_id, user_id)
                except Exception:
                    # The edit is stored. An error here would tell the agent that it is not.
                    logger.warning("Cached analytics were not cleared after a trade edit", exc_info=True)

    async def _list_other_legs(self, trade: Trade, positions: dict[str, ContractPosition], user_id: uuid.UUID) -> list[LogicalExecution]:
        return await self._exec_repo.list_active_outside_trade(
            user_id=user_id,
            account_id=trade.account_id,
            symbol=trade.symbol,
            trade_id=trade.id,
            same_contract_as=[leg for position in positions.values() for leg in (*position.opening, *position.closing)],
        )

    # ── close_trade ──────────────────────────────────────────────────────────

    async def _close(self, trade: Trade, params: CloseTradeParams, user_id: uuid.UUID) -> _EditResult:
        legs = await self._exec_repo.list_by_trade_id(trade.id)
        positions = _positions(trade, legs)
        closing_trades = [await self._get_trade(closing_id, user_id) for closing_id in params.closing_trade_ids]
        closing_legs = await self._exec_repo.list_by_trade_ids(params.closing_trade_ids)

        end_times = [leg.executed_at for trade_legs in (legs, *closing_legs.values()) for leg in trade_legs]
        if params.closed_at is not None:
            if not trade.opened_at <= params.closed_at <= datetime.now(UTC):
                raise TradeValidationError(f"closed_at must lie between the opening of the trade ({trade.opened_at.isoformat()}) and now.")
            end_times.append(params.closed_at)
        await self._check_closable(trade, positions, user_id, closed_at=max(end_times, default=datetime.now(UTC)))
        self._check_closing_trades(trade, positions, closing_trades, closing_legs)

        before = _full_view(trade, legs)
        if closing_trades:
            before["closing_trades"] = [_full_view(closing, closing_legs[closing.id]) for closing in closing_trades]
        warnings = [warning for closing in closing_trades for warning in _documentation_warnings(closing)]
        warnings += await self._other_trade_warnings(trade, positions, params.closing_trade_ids, user_id)

        open_positions = _open(positions)
        if closing_trades:
            # A closing trade can bring the conid that the trade lacks. The contracts keep the names the agent knows.
            names = {position.opening[0].id: contract for contract, position in positions.items()}
            await self._trade_service.merge_trades([trade.id, *params.closing_trade_ids], user_id, survivor_id=trade.id)
            legs = await self._exec_repo.list_by_trade_id(trade.id)
            open_positions = {names[position.opening[0].id]: position for position in _open(_positions(trade, legs)).values()}
        await self._book_out(trade, open_positions, params.prices, params.closed_at, user_id)

        await self._trade_repo.mark_manually_edited(trade.id, user_id)
        await self._execution_service.re_aggregate_trade(trade.id, user_id)
        after = _full_view(trade, await self._exec_repo.list_by_trade_id(trade.id))
        return _EditResult(before=before, after=after, warnings=warnings, journal=trade.journal)

    async def _check_closable(
        self,
        trade: Trade,
        positions: dict[str, ContractPosition],
        user_id: uuid.UUID,
        *,
        closed_at: datetime,
    ) -> None:
        overclosed = [position.contract for position in positions.values() if position.open_quantity < 0]
        if overclosed:
            raise TradeValidationError(f"More was closed than opened in contract {', '.join(overclosed)}. Correct the legs first.")
        open_positions = _open(positions)
        if not open_positions:
            raise TradeValidationError("The trade has no open contract, there is nothing to close.")
        _refuse_divided_closing_legs(trade, positions)
        for position in open_positions.values():
            leg = position.opening[0]
            opened_on = execution_effective_date(leg.executed_at, leg.currency)
            closed_on = execution_effective_date(closed_at, leg.currency)
            actions = await self._corporate_actions.list_for_execution(user_id, symbol=leg.symbol, conid=leg.conid)
            if any(opened_on < action.date <= closed_on for action in actions):
                raise TradeValidationError(
                    f"Contract {position.contract} had a corporate action while it was held, so its open quantity is not certain. "
                    "Close the trade in the web UI."
                )

    @staticmethod
    def _check_closing_trades(
        trade: Trade,
        positions: dict[str, ContractPosition],
        closing_trades: Sequence[Trade],
        closing_legs: dict[uuid.UUID, list[LogicalExecution]],
    ) -> None:
        remaining = {contract: position.open_quantity for contract, position in positions.items()}
        for closing in closing_trades:
            prefix = f"Closing trade {closing.id} does not fit:"
            if closing.account_id != trade.account_id or closing.symbol != trade.symbol:
                raise TradeValidationError(f"{prefix} it has another account or symbol.")
            legs = closing_legs.get(closing.id, [])
            if not legs:
                raise TradeValidationError(f"{prefix} it has no legs.")
            for leg, contract in zip(legs, match_positions(positions, legs), strict=True):
                if leg.open_close != "C" or leg.is_mixed_execution:
                    raise TradeValidationError(f"{prefix} leg {leg.id} is not a pure closing leg.")
                if leg.origin == EXECUTION_ORIGIN_SPLIT:
                    raise TradeValidationError(f"{prefix} leg {leg.id} is a share of an execution that was divided between trades.")
                if contract is None or positions[contract].open_quantity == 0:
                    raise TradeValidationError(f"{prefix} leg {leg.id} belongs to a contract that is not open in the trade.")
                if leg.direction == positions[contract].side:
                    raise TradeValidationError(f"{prefix} leg {leg.id} has the same direction as the open contract {contract}.")
                if leg.executed_at < positions[contract].opening[0].executed_at:
                    raise TradeValidationError(f"{prefix} leg {leg.id} was executed before contract {contract} was opened.")
                if trade.is_combo and not leg.pnl:
                    raise TradeValidationError(f"{prefix} leg {leg.id} has no P&L from the broker. State prices instead of the closing trade.")
                remaining[contract] -= leg.quantity
                if remaining[contract] < 0:
                    raise TradeValidationError(
                        f"{prefix} the closing trades hold more of contract {contract} than is open. If one order closed several trades, "
                        "close each of them with stated prices. The separate closing trade then counts its P&L a second time until the next "
                        "import with a new execution removes it. A documented closing trade stays and has to be deleted in the web UI."
                    )

    async def _other_trade_warnings(
        self,
        trade: Trade,
        positions: dict[str, ContractPosition],
        closing_trade_ids: Sequence[uuid.UUID],
        user_id: uuid.UUID,
    ) -> list[str]:
        """Name other trades that still hold a contract which is closed here, or only a closing leg of it."""
        others = await self._list_other_legs(trade, positions, user_id)
        open_contracts = _open(positions)
        grouped: dict[tuple[str, uuid.UUID], list[LogicalExecution]] = {}
        for leg, contract in zip(others, match_positions(positions, others), strict=True):
            if leg.trade_id is not None and leg.trade_id not in closing_trade_ids and contract in open_contracts:
                grouped.setdefault((contract, leg.trade_id), []).append(leg)

        warnings = []
        for (contract, other_id), legs in sorted(grouped.items(), key=lambda item: (item[0][0], str(item[0][1]))):
            if sum(leg.quantity if leg.direction == Direction.LONG else -leg.quantity for leg in legs) == 0:
                continue
            if all(leg.open_close == "C" for leg in legs):
                warnings.append(
                    f"Trade {other_id} only holds a closing leg of contract {contract}. If it closes this trade, state it in "
                    "closing_trade_ids, otherwise its P&L counts twice."
                )
            else:
                warnings.append(f"Trade {other_id} also holds contract {contract}. It is not changed.")
        return warnings

    async def _book_out(
        self,
        trade: Trade,
        open_positions: dict[str, ContractPosition],
        prices: Sequence[ClosingPrice],
        closed_at: datetime | None,
        user_id: uuid.UUID,
    ) -> None:
        """Add one manual closing leg per open contract."""
        price_by_contract = {item.contract: item for item in prices}
        if price_by_contract.keys() != open_positions.keys():
            names = ", ".join(f"{contract} ({position.side.value} {_number(position.open_quantity)})" for contract, position in open_positions.items())
            raise TradeValidationError(f"State exactly one price for each contract that is still open. Open contracts: {names or 'none'}.")
        for contract, position in open_positions.items():
            stated = price_by_contract[contract]
            source = position.opening[0]
            if closed_at is not None and closed_at < source.executed_at:
                raise TradeValidationError(f"closed_at lies before the opening of contract {contract} ({source.executed_at.isoformat()}).")
            already_closed = sum((leg.quantity for leg in position.closing), Decimal(0))
            await self._exec_repo.create(
                user_id=user_id,
                account_id=trade.account_id,
                trade_id=trade.id,
                symbol=source.symbol,
                conid=source.conid,
                asset_class=source.asset_class,
                multiplier=source.multiplier,
                currency=source.currency,
                strike=source.strike,
                expiry=source.expiry,
                option_type=source.option_type,
                direction=Direction.SHORT if position.side == Direction.LONG else Direction.LONG,
                quantity=position.open_quantity,
                price=stated.price,
                commission=stated.commission,
                executed_at=closed_at,
                pnl=position.closing_pnl(stated.price, position.open_quantity, already_closed).quantize(_PNL_PRECISION),
                open_close="C",
                origin=EXECUTION_ORIGIN_MANUAL,
                deleted=False,
                user_modified=False,
                is_mixed_execution=False,
            )

    # ── edit_trade_leg ───────────────────────────────────────────────────────

    async def _edit_leg(self, trade: Trade, leg: LogicalExecution, params: EditTradeLegParams, user_id: uuid.UUID) -> _EditResult:
        if leg.origin == EXECUTION_ORIGIN_SPLIT:
            raise TradeValidationError("The leg is a share of an execution that was divided between trades and cannot be edited.")
        if params.executed_at is not None and params.executed_at > datetime.now(UTC):
            raise TradeValidationError("executed_at must not be in the future.")
        if params.pnl is not None and not trade.is_combo:
            raise TradeValidationError("pnl has no effect here: the P&L of a trade that is not a spread is computed from its prices.")

        legs = await self._exec_repo.list_by_trade_id(trade.id)
        before = _full_view(trade, legs)
        flaws_before = _flaws(trade, legs)
        changes = {name: getattr(params, name) for name in LEG_FIELDS if getattr(params, name) is not None}
        warnings: list[str] = []
        if trade.is_combo:
            positions = _positions(trade, legs)
            _refuse_divided_closing_legs(trade, positions)
            position = next(item for item in positions.values() if leg in item.opening or leg in item.closing)
            reprices = params.price is not None or params.quantity is not None
            if leg in position.opening:
                if params.pnl is not None:
                    raise TradeValidationError("pnl can only be changed on a closing leg.")
                if reprices and position.closing:
                    warnings.append(
                        f"The P&L does not change: the closing legs of contract {position.contract} keep their stored P&L. "
                        "Correct it on the closing leg if needed."
                    )
            elif reprices and params.pnl is None:
                changes["pnl"] = _recomputed_pnl(position, leg, params)

        await self._execution_service.apply_execution_update(leg.id, user_id, LogicalExecutionUpdate(**changes))
        await self._trade_repo.mark_manually_edited(trade.id, user_id)
        legs = await self._exec_repo.list_by_trade_id(trade.id)
        _refuse_new_flaws(flaws_before, _flaws(trade, legs))
        return _EditResult(before=before, after=_full_view(trade, legs), warnings=warnings, journal=trade.journal)


def _positions(trade: Trade, legs: Sequence[LogicalExecution]) -> dict[str, ContractPosition]:
    return contract_positions(legs, single_contract_side=None if trade.is_combo else trade.direction)


def _open(positions: dict[str, ContractPosition]) -> dict[str, ContractPosition]:
    return {contract: position for contract, position in positions.items() if position.open_quantity > 0}


def _refuse_divided_closing_legs(trade: Trade, positions: dict[str, ContractPosition]) -> None:
    """Recomputing a spread that holds only a share of a closing execution would lose or double P&L."""
    if trade.is_combo and any(leg.origin == EXECUTION_ORIGIN_SPLIT for position in positions.values() for leg in position.closing):
        raise TradeValidationError("A closing leg of the spread is a share of an execution that was divided between trades.")


@dataclass(frozen=True)
class _Flaws:
    """What is wrong with the legs of one contract. Imported data can already be flawed before an edit."""

    side: Direction
    overclosed: Decimal
    closed_before_opened: bool


def _flaws(trade: Trade, legs: Sequence[LogicalExecution]) -> dict[str, _Flaws]:
    if trade.is_combo:
        groups = [(contract, position.side, position.opening, position.closing) for contract, position in _positions(trade, legs).items()]
    else:
        opening = tuple(leg for leg in legs if leg.direction == trade.direction)
        groups = [(trade.symbol, trade.direction, opening, tuple(leg for leg in legs if leg.direction != trade.direction))]
    return {
        contract: _Flaws(
            side=side,
            overclosed=max(sum((leg.quantity for leg in closing), Decimal(0)) - sum((leg.quantity for leg in opening), Decimal(0)), Decimal(0)),
            closed_before_opened=bool(opening and closing) and min(leg.executed_at for leg in closing) < min(leg.executed_at for leg in opening),
        )
        for contract, side, opening, closing in groups
    }


def _refuse_new_flaws(before: dict[str, _Flaws], after: dict[str, _Flaws]) -> None:
    """Refuse an edit that adds a flaw. One that reduces an existing flaw is a repair and must pass."""
    for contract, flaws in after.items():
        if flaws.overclosed > before[contract].overclosed:
            raise TradeValidationError("With this quantity more would be closed than opened.")
        if flaws.side != before[contract].side or flaws.closed_before_opened > before[contract].closed_before_opened:
            raise TradeValidationError("With this time the contract would be closed before it was opened.")


def _recomputed_pnl(position: ContractPosition, leg: LogicalExecution, params: EditTradeLegParams) -> Decimal:
    order = (params.executed_at or leg.executed_at, *leg_order(leg)[1:])
    earlier = [other for other in position.closing if other is not leg and leg_order(other) < order]
    pnl = position.closing_pnl(
        leg.price if params.price is None else params.price,
        leg.quantity if params.quantity is None else params.quantity,
        sum((other.quantity for other in earlier), Decimal(0)),
    )
    return pnl.quantize(_PNL_PRECISION)


def _documentation_warnings(closing: Trade) -> list[str]:
    counted = {
        "notes": len(closing.trade_notes),
        "images": len(closing.image_urls),
        "annotations": len(closing.annotation_assignments),
    }
    lost = [f"{count} {name}" for name, count in counted.items() if count]
    single = {
        "playbook": closing.playbook_id,
        "rating": closing.user_rating,
        "chart link": closing.tradingview_link,
        "stop loss": closing.stop_loss,
        "take profit": closing.take_profit,
    }
    lost += [name for name, value in single.items() if value is not None and value != ""]
    if not lost:
        return []
    return [f"Closing trade {closing.id} is deleted. This part of its documentation is lost: {', '.join(lost)}. Journal and tags are kept."]


def _confirmation_code(result: _EditResult) -> str:
    """Hash the result of an edit. Ids of legs that the edit creates differ on each run and are left out."""
    known_ids = {leg["id"] for view in (result.before, *result.before.get("closing_trades", [])) for leg in view["legs"]}
    after_legs = [leg if leg["id"] in known_ids else {**leg, "id": None} for leg in result.after["legs"]]
    payload = {
        "before": result.before,
        "after": {**result.after, "legs": after_legs},
        "warnings": result.warnings,
        "journal": result.journal,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def _number(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return "0" if value == 0 else f"{value.normalize():f}"


def _time(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat()


def _trade_view(trade: Trade) -> dict[str, Any]:
    return {
        "id": str(trade.id),
        "symbol": trade.symbol,
        "direction": trade.direction.value,
        "is_spread": trade.is_combo,
        "quantity": _number(trade.quantity),
        "entry_price": _number(trade.entry_price),
        "exit_price": _number(trade.exit_price),
        "opened_at": _time(trade.opened_at),
        "closed_at": _time(trade.closed_at),
        "pnl": _number(trade.pnl),
        "commission": _number(trade.commission),
        "net_pnl": _number(trade.net_pnl),
        "currency": trade.currency,
        "tags": sorted(item.taxonomy.name for item in trade.taxonomy_assignments),
    }


def _full_view(trade: Trade, legs: Sequence[LogicalExecution]) -> dict[str, Any]:
    return {**_trade_view(trade), "legs": _leg_views(trade, legs)}


def _leg_views(trade: Trade, legs: Sequence[LogicalExecution]) -> list[dict[str, Any]]:
    keys = identify_contracts(legs)
    if not trade.is_combo:
        single = next((key for key in keys if key is not None), trade.symbol)
        keys = [key or single for key in keys]
    views = [_leg_view(leg, key) for leg, key in zip(legs, keys, strict=True)]
    # The id decides last: ids of new legs differ between preview and confirmed run.
    return sorted(views, key=lambda view: (view["executed_at"], str(view["contract"]), view["side"], view["origin"], view["quantity"], view["id"]))


def _leg_view(leg: LogicalExecution, contract: str | None) -> dict[str, Any]:
    return {
        "id": str(leg.id),
        "contract": contract,
        **_terms_view(leg),
        "side": leg.direction.value,
        "open_close": leg.open_close,
        "quantity": _number(leg.quantity),
        "price": _number(leg.price),
        "commission": _number(leg.commission),
        "pnl": _number(leg.pnl),
        "executed_at": _time(leg.executed_at),
        "origin": leg.origin,
    }


def _open_contract_view(position: ContractPosition) -> dict[str, Any]:
    already_closed = sum((leg.quantity for leg in position.closing), Decimal(0))
    return {
        "contract": position.contract,
        **_terms_view(position.opening[0]),
        "side": position.side.value,
        "quantity": _number(position.open_quantity),
        "average_entry": _number(position.entry_price(position.open_quantity, already_closed).quantize(_PNL_PRECISION)),
    }


def _terms_view(leg: LogicalExecution) -> dict[str, Any]:
    return {
        "expiry": leg.expiry.isoformat() if leg.expiry else None,
        "option_type": leg.option_type,
        "strike": _number(leg.strike),
        "multiplier": leg.multiplier,
    }
