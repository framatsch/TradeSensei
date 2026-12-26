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

"""MCP tools that start a broker import and return key figures."""

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic_core import to_jsonable_python
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.mcp_hints import ADDS, READ_ONLY
from app.core.exceptions import (
    AccountNotFoundError,
    ImportAlreadyRunningError,
    ImportNotPossibleError,
    PortfolioNotFoundError,
    UpstreamServiceUnavailableError,
)
from app.core.token_permissions import TokenPermission
from app.models.pat import PersonalAccessToken
from app.schemas.performance_report import PerformanceReportParams
from app.services.broker_import_tool_service import BrokerImportToolService
from app.services.performance_report_service import PerformanceReportService

_MAX_IMPORT_DAYS = 365
_DEFAULT_IMPORT_DAYS = 30


class ImportFromBrokerParams(BaseModel):
    """Input of ``import_from_broker``."""

    model_config = ConfigDict(extra="forbid")

    account_id: uuid.UUID
    days: int = Field(default=_DEFAULT_IMPORT_DAYS, ge=1, le=_MAX_IMPORT_DAYS)


async def _handle_import_from_broker(user_id: uuid.UUID, db: AsyncSession, arguments: dict[str, Any], token: PersonalAccessToken) -> dict[str, Any]:
    params = ImportFromBrokerParams.model_validate(arguments)
    try:
        return await BrokerImportToolService(db).import_account(params.account_id, params.days, user_id, token.id)
    except (AccountNotFoundError, ImportNotPossibleError, ImportAlreadyRunningError, UpstreamServiceUnavailableError) as exc:
        raise ValueError(str(exc)) from exc


async def _handle_get_performance_report(user_id: uuid.UUID, db: AsyncSession, arguments: dict[str, Any], token: PersonalAccessToken) -> dict[str, Any]:
    params = PerformanceReportParams.model_validate(arguments)
    try:
        report = await PerformanceReportService(db).get_report(params, user_id, accounts_limited=token.account_ids is not None)
    except (AccountNotFoundError, PortfolioNotFoundError) as exc:
        raise ValueError(str(exc)) from exc
    result: dict[str, Any] = to_jsonable_python(report)
    return result


IMPORT_AND_REPORT_TOOLS: dict[str, dict[str, Any]] = {
    "import_from_broker": {
        "description": (
            "Import new trades of one account from its broker, for example through IBKR Flex. Returns the number of new and skipped trades and warnings. "
            "Edited trades are not overwritten. It can take several minutes: if the call times out, the import continues, and last_import in list_accounts "
            "shows the outcome. Call it once per account, and only if can_import in list_accounts is true. "
            "SnapTrade accounts ignore days and load the full history."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_id": {"type": "string", "format": "uuid"},
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MAX_IMPORT_DAYS,
                    "default": _DEFAULT_IMPORT_DAYS,
                    "description": "Number of past days to load.",
                },
            },
            "required": ["account_id"],
        },
        "handler": _handle_import_from_broker,
        "permission": TokenPermission.IMPORT_RUN,
        "annotations": ADDS,
        "needs_token": True,
    },
    "get_performance_report": {
        "description": (
            "Return key figures of a portfolio for closed trades: P&L, win rate, profit factor, expectancy, maximum drawdown, "
            "and P&L, number of trades and win rate per month, symbol and asset class. All P&L is after commission. Rates are from 0 to 1. "
            "Currencies are never added up: with several of them the totals are null, and the figures are listed per currency. "
            "Spreads have the asset class COMBO. Single trades are not listed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "portfolio_id": {"type": "string", "format": "uuid", "description": "Portfolio id from list_portfolios."},
                "account_id": {"type": "string", "format": "uuid", "description": "Only this account of the portfolio."},
                "date_from": {"type": "string", "format": "date", "description": "First closing day, inclusive, in UTC."},
                "date_to": {"type": "string", "format": "date", "description": "Last closing day, inclusive, in UTC."},
            },
            "required": ["portfolio_id"],
        },
        "handler": _handle_get_performance_report,
        "permission": TokenPermission.REPORTS_READ,
        "annotations": READ_ONLY,
        "needs_token": True,
    },
}
