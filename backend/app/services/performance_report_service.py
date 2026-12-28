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

"""Key figures of a portfolio for the MCP tool ``get_performance_report``."""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AccountNotFoundError, PortfolioNotFoundError
from app.repositories.account_repository import AccountRepository
from app.repositories.analytics_repository import AnalyticsRepository, BreakdownRow
from app.repositories.portfolio_repository import PortfolioRepository
from app.schemas.analytics import AnalyticsSummaryRequest, DashboardFilterConfig
from app.schemas.performance_report import PerformanceReportParams
from app.services.analytics_service import AnalyticsService


class PerformanceReportService:
    """Combines the summary of the reporting page with breakdowns of the same trades."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._analytics = AnalyticsService(session)
        self._analytics_repo = AnalyticsRepository()
        self._account_repo = AccountRepository(session)
        self._portfolio_repo = PortfolioRepository(session)

    async def get_report(self, params: PerformanceReportParams, user_id: uuid.UUID, *, accounts_limited: bool) -> dict[str, Any]:
        """Return key figures and breakdowns of closed trades, after commission.

        Args:
            params: Portfolio, and optionally one account and a period.
            user_id: Owner of the portfolio.
            accounts_limited: Whether the session only shows some accounts of the user.

        Raises:
            PortfolioNotFoundError: If the portfolio does not belong to the user or has no allowed account.
            AccountNotFoundError: If the account does not belong to the portfolio or is not allowed.
        """
        account_ids = await self._account_repo.list_ids_of_portfolio(params.portfolio_id, user_id)
        portfolio = await self._portfolio_repo.get_by_id(params.portfolio_id, user_id)
        if portfolio is None or (accounts_limited and not account_ids):
            raise PortfolioNotFoundError(f"Portfolio {params.portfolio_id} not found.")
        if params.account_id is not None:
            if params.account_id not in account_ids:
                raise AccountNotFoundError(f"Account {params.account_id} not found.")
            account_ids = [params.account_id]

        # The figures are cached for the reporting page. The cache does not know the filter of the session, so a limit must be stated.
        # An empty list would mean all accounts. It cannot occur with a limit, see above.
        filter_config = DashboardFilterConfig(
            status="closed",
            account_ids=account_ids if accounts_limited or params.account_id is not None else None,
            date_from=params.date_from,
            date_to=params.date_to,
        )
        summary = await self._analytics.get_summary(
            portfolio_id=params.portfolio_id,
            user_id=user_id,
            request=AnalyticsSummaryRequest(filter_config=filter_config),
            refresh=True,
        )
        figures = summary.model_dump(exclude={"equity_curve", "drawdown_curve", "fx_rate_missing_trade_ids"})
        if summary.multi_currency_warning:
            # The service computes these across currencies, which has no meaning.
            figures.update(profit_factor=None, max_drawdown=None, max_drawdown_abs=None)
        for entry in figures["currencies"] or []:
            entry["total_pnl"] = entry["gross_profit"] + entry["gross_loss"]

        rows = await self._analytics_repo.compute_breakdowns(
            portfolio_id=params.portfolio_id,
            user_id=user_id,
            filter_config=filter_config,
            session=self._session,
        )
        return {
            "portfolio_id": params.portfolio_id,
            "account_id": params.account_id,
            "date_from": params.date_from,
            "date_to": params.date_to,
            "summary": figures,
            "by_month": _breakdown(rows, "month"),
            "by_symbol": _breakdown(rows, "symbol"),
            "by_asset_class": _breakdown(rows, "asset_class"),
        }


def _breakdown(rows: list[BreakdownRow], dimension: str) -> list[dict[str, Any]]:
    return [
        {
            dimension: row["value"],
            "currency": row["currency"],
            "pnl": row["pnl"],
            "trades": row["trades"],
            "win_rate": Decimal(row["winning_trades"]) / Decimal(row["trades"]),
        }
        for row in rows
        if row["dimension"] == dimension
    ]
