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

"""Session filter that hides everything outside the accounts of an MCP token.

The filter covers ORM selects, bulk updates and bulk deletes, including aliases
and relationships that are loaded later. It does not cover raw SQL, inserts, or
statements on ``Model.__table__``.
"""

import uuid
from collections.abc import Generator, Sequence
from contextlib import contextmanager

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, with_loader_criteria

from app.models.account import Account
from app.models.broker_import_run import BrokerImportRun
from app.models.logical_execution import LogicalExecution
from app.models.trade import Trade
from app.models.trade_note import TradeNote

_FILTER_KEY = "account_limit_filter"


@contextmanager
def limited_to_accounts(session: AsyncSession, account_ids: Sequence[uuid.UUID] | None) -> Generator[None]:
    """Hide trades, legs, notes, accounts and import runs of all other accounts. ``None`` means no limit."""
    if account_ids is None:
        yield
        return

    # A table alias of its own, so that the subquery is not tied to the trades of the outer statement.
    trades = Trade.__table__.alias()
    conditions = {
        Trade: Trade.account_id.in_(account_ids),
        LogicalExecution: LogicalExecution.account_id.in_(account_ids),
        Account: Account.id.in_(account_ids),
        BrokerImportRun: BrokerImportRun.account_id.in_(account_ids),
        TradeNote: TradeNote.trade_id.in_(select(trades.c.id).where(trades.c.account_id.in_(account_ids))),
    }
    options = [with_loader_criteria(model, condition, include_aliases=True) for model, condition in conditions.items()]

    def add_conditions(state: ORMExecuteState) -> None:
        if state.is_select or state.is_update or state.is_delete:
            state.statement = state.statement.options(*options)

    event.listen(session.sync_session, "do_orm_execute", add_conditions)
    session.info[_FILTER_KEY] = add_conditions
    try:
        yield
    finally:
        del session.info[_FILTER_KEY]
        event.remove(session.sync_session, "do_orm_execute", add_conditions)


@contextmanager
def account_limit_lifted(session: AsyncSession) -> Generator[None]:
    """Work without the filter. Check every id given by the client with the filter first.

    Select only columns for that check: an object that was loaded with the
    filter keeps it for relationships that are loaded later.
    """
    add_conditions = session.info.get(_FILTER_KEY)
    if add_conditions is None:
        yield
        return
    event.remove(session.sync_session, "do_orm_execute", add_conditions)
    try:
        yield
    finally:
        event.listen(session.sync_session, "do_orm_execute", add_conditions)
