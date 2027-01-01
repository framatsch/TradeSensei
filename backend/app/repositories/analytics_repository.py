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

"""Repository for set-based analytics aggregation queries."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal, TypedDict

from sqlalchemy import Date, String, and_, case, cast, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models.account import Account
from app.models.trade import Trade
from app.models.trade_taxonomy import TradeTaxonomy
from app.schemas.analytics import DashboardFilterConfig


class EquityRow(TypedDict):
    """Raw equity input row returned from SQL."""

    trade_id: uuid.UUID
    closed_date: date
    pnl: Decimal
    currency: str | None


class RawAggregates(TypedDict):
    """Aggregate data needed for AnalyticsService response assembly."""

    total_trades: int
    winning_trades: int
    losing_trades: int
    gross_profit: Decimal
    gross_loss: Decimal
    avg_win: Decimal
    avg_loss: Decimal
    avg_trade_duration_hours: Decimal | None
    equity_rows: list[EquityRow]


class BreakdownRow(TypedDict):
    """Result of all trades of one month, symbol or asset class in one currency."""

    dimension: Literal["month", "symbol", "asset_class"]
    value: str
    currency: str
    trades: int
    winning_trades: int
    pnl: Decimal


class AnalyticsRepository:
    """SQL-only analytics repository for summary computations."""

    @staticmethod
    def _base_predicates(
        portfolio_id: uuid.UUID,
        user_id: uuid.UUID,
        filter_config: DashboardFilterConfig,
    ) -> list[ColumnElement[bool]]:
        predicates: list[ColumnElement[bool]] = [
            Trade.user_id == user_id,
            Trade.account_id == Account.id,
            Account.portfolio_id == portfolio_id,
        ]

        if filter_config.status == "closed":
            predicates.append(Trade.closed_at.is_not(None))
            predicates.append(Trade.pnl.is_not(None))
        elif filter_config.status == "open":
            predicates.append(Trade.closed_at.is_(None))

        if filter_config.date_from is not None:
            predicates.append(cast(Trade.closed_at, Date) >= filter_config.date_from)
        if filter_config.date_to is not None:
            predicates.append(cast(Trade.closed_at, Date) <= filter_config.date_to)
        if filter_config.direction is not None:
            predicates.append(Trade.direction == filter_config.direction)
        if filter_config.account_ids:
            predicates.append(Trade.account_id.in_(filter_config.account_ids))
        if filter_config.playbook_ids:
            predicates.append(Trade.playbook_id.in_(filter_config.playbook_ids))
        if filter_config.symbols:
            symbol_conditions = [Trade.symbol.ilike(f"{sym}%") for sym in filter_config.symbols]
            predicates.append(or_(*symbol_conditions))
        if filter_config.excluded_symbols:
            for sym in filter_config.excluded_symbols:
                predicates.append(Trade.symbol.not_ilike(f"{sym}%"))
        if filter_config.asset_classes:
            predicates.append(Trade.asset_class.in_(filter_config.asset_classes))

        return predicates

    async def compute_summary(
        self,
        *,
        portfolio_id: uuid.UUID,
        user_id: uuid.UUID,
        filter_config: DashboardFilterConfig,
        session: AsyncSession,
    ) -> RawAggregates:
        """Compute scalar aggregates and equity rows using SQL queries only.

        Counts closed trades only, whatever the status filter says: an open trade has
        no close date for the curves, and as a zero result it would lower the win rate.
        """
        predicates = self._base_predicates(portfolio_id, user_id, filter_config)
        predicates += [Trade.closed_at.is_not(None), Trade.pnl.is_not(None)]

        if filter_config.taxonomy_ids:
            taxonomy_subquery = (
                select(TradeTaxonomy.trade_id)
                .where(TradeTaxonomy.taxonomy_id.in_(filter_config.taxonomy_ids))
                .group_by(TradeTaxonomy.trade_id)
                .having(func.count(func.distinct(TradeTaxonomy.taxonomy_id)) == len(filter_config.taxonomy_ids))
            )
            predicates.append(Trade.id.in_(taxonomy_subquery))

        eff_pnl = func.coalesce(Trade.net_pnl, Trade.pnl)
        aggregate_stmt = (
            select(
                func.count(Trade.id).label("total_trades"),
                func.sum(case((eff_pnl > 0, 1), else_=0)).label("winning_trades"),
                func.sum(case((eff_pnl < 0, 1), else_=0)).label("losing_trades"),
                func.coalesce(
                    func.sum(case((eff_pnl > 0, eff_pnl), else_=0)),
                    0,
                ).label("gross_profit"),
                func.coalesce(
                    func.sum(case((eff_pnl < 0, eff_pnl), else_=0)),
                    0,
                ).label("gross_loss"),
                func.avg(case((eff_pnl > 0, eff_pnl), else_=None)).label("avg_win"),
                func.avg(case((eff_pnl < 0, eff_pnl), else_=None)).label("avg_loss"),
                func.avg(func.extract("epoch", Trade.closed_at - Trade.opened_at) / 3600).label("avg_trade_duration_hours"),
            )
            .select_from(Trade)
            .join(Account, Account.id == Trade.account_id)
            .where(and_(*predicates))
        )
        aggregate_row = (await session.execute(aggregate_stmt)).one()

        equity_stmt = (
            select(
                Trade.id.label("trade_id"),
                cast(Trade.closed_at, Date).label("closed_date"),
                func.coalesce(Trade.net_pnl, Trade.pnl).label("pnl"),
                Trade.currency.label("currency"),
            )
            .select_from(Trade)
            .join(Account, Account.id == Trade.account_id)
            .where(and_(*predicates))
            .order_by(Trade.closed_at.asc(), Trade.id.asc())
        )
        equity_rows = [
            EquityRow(
                trade_id=row.trade_id,
                closed_date=row.closed_date,
                pnl=Decimal(str(row.pnl)) if row.pnl is not None else Decimal("0"),
                currency=row.currency,
            )
            for row in (await session.execute(equity_stmt)).all()
        ]

        return RawAggregates(
            total_trades=int(aggregate_row.total_trades or 0),
            winning_trades=int(aggregate_row.winning_trades or 0),
            losing_trades=int(aggregate_row.losing_trades or 0),
            gross_profit=Decimal(str(aggregate_row.gross_profit or 0)),
            gross_loss=Decimal(str(aggregate_row.gross_loss or 0)),
            avg_win=Decimal(str(aggregate_row.avg_win or 0)),
            avg_loss=Decimal(str(aggregate_row.avg_loss or 0)),
            avg_trade_duration_hours=(Decimal(str(aggregate_row.avg_trade_duration_hours)) if aggregate_row.avg_trade_duration_hours is not None else None),
            equity_rows=equity_rows,
        )

    async def compute_breakdowns(
        self,
        *,
        portfolio_id: uuid.UUID,
        user_id: uuid.UUID,
        filter_config: DashboardFilterConfig,
        session: AsyncSession,
    ) -> list[BreakdownRow]:
        """Return P&L after commission per month, symbol and asset class, each per currency.

        Counts the same trades and the same P&L as :meth:`compute_summary`.
        Taxonomy filters are not supported.
        """
        trades = (
            select(
                func.to_char(cast(Trade.closed_at, Date), "YYYY-MM").label("month"),
                Trade.symbol.label("symbol"),
                case((Trade.is_combo, "COMBO"), else_=func.coalesce(cast(Trade.asset_class, String), "UNK")).label("asset_class"),
                func.coalesce(Trade.currency, "UNK").label("currency"),
                func.coalesce(Trade.net_pnl, Trade.pnl).label("pnl"),
            )
            .join(Account, Account.id == Trade.account_id)
            .where(and_(*self._base_predicates(portfolio_id, user_id, filter_config)))
            .subquery()
        )
        columns = trades.c
        stmt = select(
            columns.month,
            columns.symbol,
            columns.asset_class,
            columns.currency,
            func.count().label("trades"),
            func.count().filter(columns.pnl > 0).label("winning_trades"),
            func.sum(columns.pnl).label("pnl"),
        ).group_by(
            func.grouping_sets(
                tuple_(columns.currency, columns.month),
                tuple_(columns.currency, columns.symbol),
                tuple_(columns.currency, columns.asset_class),
            )
        )
        # Each row has a value in exactly one of the three columns: none of them is null in the subquery.
        dimensions: tuple[Literal["month", "symbol", "asset_class"], ...] = ("month", "symbol", "asset_class")
        rows = [
            BreakdownRow(
                dimension=dimension,
                value=value,
                currency=row.currency,
                trades=row.trades,
                winning_trades=row.winning_trades,
                pnl=row.pnl,
            )
            for row in (await session.execute(stmt)).all()
            for dimension in dimensions
            if (value := getattr(row, dimension)) is not None
        ]
        return sorted(rows, key=lambda row: (row["dimension"], row["value"], row["currency"]))
