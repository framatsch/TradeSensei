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
"""Tests for the MCP tool ``get_performance_report``."""

import json
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.trade import AssetClass, Direction, Trade
from app.schemas.analytics import AnalyticsSummary
from app.services.analytics_service import AnalyticsService
from app.services.cache_service import CacheService
from tests.mcp_helpers import call, call_legacy, create_token
from tests.test_mcp_api import _create_portfolio_and_account
from tests.test_pat_api import _register_and_login

pytestmark = pytest.mark.integration

_BREAKDOWNS = {"by_month": "month", "by_symbol": "symbol", "by_asset_class": "asset_class"}


@dataclass
class _Data:
    client: AsyncClient
    session: AsyncSession
    headers: dict[str, str]
    user_id: uuid.UUID
    portfolio_id: str
    account_a: str
    account_b: str
    token: str

    async def add(self, account_id: str, symbol: str, pnl: str, closed: str | None, **fields: Any) -> None:
        """Add a trade. ``pnl`` is the P&L after commission unless ``net_pnl`` is given."""
        values: dict[str, Any] = {"asset_class": AssetClass.EQUITY, "currency": "USD", "net_pnl": Decimal(pnl), **fields}
        self.session.add(
            Trade(
                user_id=self.user_id,
                account_id=uuid.UUID(account_id),
                symbol=symbol,
                direction=Direction.LONG,
                quantity=Decimal(1),
                entry_price=Decimal(100),
                opened_at=datetime(2026, 1, 1, tzinfo=UTC),
                closed_at=datetime.fromisoformat(closed) if closed else None,
                pnl=Decimal(pnl),
                **values,
            )
        )
        await self.session.flush()

    async def report(self, **arguments: Any) -> dict[str, Any]:
        return await call(self.client, self.token, "get_performance_report", {"portfolio_id": self.portfolio_id, **arguments})

    async def limit_to(self, *account_ids: str) -> None:
        self.token = (await create_token(self.client, self.headers, ["reports:read"], account_ids))["token"]

    async def page(self, **filters: Any) -> dict[str, Any]:
        """Return the summary that the reporting page shows."""
        answer = await self.client.post(
            f"/api/v1/portfolios/{self.portfolio_id}/analytics/summary", json={"filter_config": {"status": "closed", **filters}}, headers=self.headers
        )
        assert answer.status_code == 200, answer.text
        summary: dict[str, Any] = answer.json()["data"]
        return summary


@pytest_asyncio.fixture()
async def data(client: AsyncClient, db_session: AsyncSession) -> AsyncGenerator[_Data]:
    headers = await _register_and_login(client)
    user_id = uuid.UUID((await client.get("/api/v1/users/me", headers=headers)).json()["data"]["id"])
    portfolio_id, account_a = await _create_portfolio_and_account(client, headers, "A")
    _, account_b = await _create_portfolio_and_account(client, headers, "B")
    await db_session.execute(update(Account).where(Account.id == uuid.UUID(account_b)).values(portfolio_id=uuid.UUID(portfolio_id)))
    token = await create_token(client, headers, ["reports:read"])
    yield _Data(client, db_session, headers, user_id, portfolio_id, account_a, account_b, token["token"])


async def _add_trades(data: _Data) -> None:
    await data.add(data.account_a, "AAPL", "100", "2026-02-27T20:00:00+00:00")
    await data.add(data.account_a, "AAPL", "-40", "2026-03-02T15:00:00+00:00")
    await data.add(data.account_a, "FEES", "2", "2026-03-03T15:00:00+00:00", commission=Decimal(3), net_pnl=Decimal(-1))
    await data.add(data.account_a, "SPY", "30", "2026-03-31T23:59:59+00:00", asset_class=None, is_combo=True)
    await data.add(data.account_a, "ODD", "7", "2026-04-01T00:00:00+00:00", asset_class=None)
    await data.add(data.account_a, "EVEN", "0", "2026-04-02T00:00:00+00:00", asset_class=AssetClass.OPTION)
    await data.add(data.account_a, "OPEN", "0", None)
    await data.add(data.account_b, "MSFT", "500", "2026-03-10T00:00:00+00:00")


async def test_figures_equal_the_reporting_page_and_breakdowns_add_up(data: _Data) -> None:
    await _add_trades(data)
    await data.session.execute(update(Account).where(Account.id == uuid.UUID(data.account_b)).values(is_active=False))

    for arguments, filters in (
        ({}, {}),
        ({"account_id": data.account_a}, {"account_ids": [data.account_a]}),
        ({"date_from": "2026-03-02", "date_to": "2026-03-31"}, {"date_from": "2026-03-02", "date_to": "2026-03-31"}),
    ):
        report = await data.report(**arguments)
        summary, page = report["summary"], await data.page(**filters)
        assert summary["total_trades"] > 0
        curves = {"equity_curve", "drawdown_curve", "fx_rate_missing_trade_ids"}
        page_currencies = page.pop("currencies")
        report_currencies = summary.pop("currencies")
        assert summary == {key: value for key, value in page.items() if key not in curves}
        assert [{key: value for key, value in entry.items() if key != "total_pnl"} for entry in report_currencies or []] == (page_currencies or [])
        for name in _BREAKDOWNS:
            assert sum(Decimal(entry["pnl"]) for entry in report[name]) == Decimal(summary["total_pnl"]), name
            assert sum(entry["trades"] for entry in report[name]) == summary["total_trades"], name


async def test_breakdowns(data: _Data) -> None:
    await _add_trades(data)
    report = await data.report(account_id=data.account_a)

    def entries(name: str) -> list[tuple[str, str, Decimal, int, Decimal]]:
        return [
            (entry[_BREAKDOWNS[name]], entry["currency"], Decimal(entry["pnl"]), entry["trades"], round(Decimal(entry["win_rate"]), 2))
            for entry in report[name]
        ]

    # The trade FEES made 2.00 before and lost 1.00 after commission.
    assert entries("by_month") == [
        ("2026-02", "USD", Decimal(100), 1, Decimal(1)),
        ("2026-03", "USD", Decimal(-11), 3, Decimal("0.33")),
        ("2026-04", "USD", Decimal(7), 2, Decimal("0.5")),
    ]
    assert entries("by_symbol") == [
        ("AAPL", "USD", Decimal(60), 2, Decimal("0.5")),
        ("EVEN", "USD", Decimal(0), 1, Decimal(0)),
        ("FEES", "USD", Decimal(-1), 1, Decimal(0)),
        ("ODD", "USD", Decimal(7), 1, Decimal(1)),
        ("SPY", "USD", Decimal(30), 1, Decimal(1)),
    ]
    assert entries("by_asset_class") == [
        ("COMBO", "USD", Decimal(30), 1, Decimal(1)),
        ("EQUITY", "USD", Decimal(59), 3, Decimal("0.33")),
        ("OPTION", "USD", Decimal(0), 1, Decimal(0)),
        ("UNK", "USD", Decimal(7), 1, Decimal(1)),
    ]
    assert Decimal(report["summary"]["total_pnl"]) == 96


async def test_currencies_are_never_added_up(data: _Data) -> None:
    await data.add(data.account_a, "AAPL", "100", "2026-02-01T00:00:00+00:00")
    await data.add(data.account_a, "AAPL", "-30", "2026-02-02T00:00:00+00:00")
    await data.add(data.account_a, "AAPL", "-50", "2026-02-03T00:00:00+00:00", currency="EUR")

    report = await data.report()

    summary = report["summary"]
    assert [summary[key] for key in ("total_pnl", "profit_factor", "max_drawdown", "max_drawdown_abs")] == [None] * 4
    assert [summary[key] for key in ("expectancy", "gross_profit", "gross_loss", "avg_win", "avg_loss")] == [None] * 5
    assert {entry["currency"]: Decimal(entry["total_pnl"]) for entry in summary["currencies"]} == {"USD": Decimal(70), "EUR": Decimal(-50)}
    for name in _BREAKDOWNS:
        assert [(entry["currency"], Decimal(entry["pnl"])) for entry in report[name]] == [("EUR", Decimal(-50)), ("USD", Decimal(70))]


async def test_report_does_not_open_trades(data: _Data) -> None:
    await _add_trades(data)
    created = await create_token(data.client, data.headers, ["reports:read"])

    report = await call_legacy(data.client, created, "get_performance_report", {"portfolio_id": data.portfolio_id})

    assert report["summary"]["total_trades"] == 7
    assert "trades:read" in (await call(data.client, created["token"], "get_trade", {"trade_id": str(uuid.uuid4())}))["message"]
    text = json.dumps(report)
    for private in ("journal", "note", "curve", "price", "trade_id", "leg"):
        assert private not in text


async def test_limited_token_sees_only_its_accounts(data: _Data) -> None:
    await _add_trades(data)
    everything = await data.report()
    only_a = await data.report(account_id=data.account_a)
    await data.limit_to(data.account_a)

    assert {**await data.report(), "account_id": data.account_a} == only_a == await data.report(account_id=data.account_a)
    assert only_a != everything
    assert (await data.report(account_id=data.account_b))["message"] == f"Account {data.account_b} not found."

    other_portfolio, other_account = await _create_portfolio_and_account(data.client, data.headers, "C")
    assert (await data.report(portfolio_id=other_portfolio))["message"] == f"Portfolio {other_portfolio} not found."
    await data.limit_to(other_account)
    assert (await data.report())["message"] == f"Portfolio {data.portfolio_id} not found."


async def test_foreign_portfolio_and_wrong_account_are_not_found(data: _Data) -> None:
    foreign_portfolio, foreign_account = await _create_portfolio_and_account(data.client, await _register_and_login(data.client), "F")
    _, account_elsewhere = await _create_portfolio_and_account(data.client, data.headers, "E")

    assert (await data.report(portfolio_id=foreign_portfolio))["message"] == f"Portfolio {foreign_portfolio} not found."
    for account_id in (foreign_account, account_elsewhere, str(uuid.uuid4())):
        assert (await data.report(account_id=account_id))["message"] == f"Account {account_id} not found."


@pytest.mark.parametrize("limited", [False, True])
async def test_no_closed_trades(data: _Data, limited: bool) -> None:
    await data.add(data.account_a, "OPEN", "0", None)
    if limited:
        await data.limit_to(data.account_a)

    report = await data.report()

    assert report["summary"]["total_trades"] == 0
    assert [report[name] for name in _BREAKDOWNS] == [[], [], []]


@pytest.mark.parametrize(
    "arguments", [{"date_from": "2026-03-02", "date_to": "2026-03-01"}, {"date_from": "yesterday"}, {"acount_id": "x"}, {"portfolio_id": "x"}], ids=str
)
async def test_invalid_arguments_are_refused(data: _Data, arguments: dict[str, Any]) -> None:
    assert (await data.report(**arguments))["code"] == -32602


async def test_empty_account_list_never_reaches_the_service(data: _Data) -> None:
    """The service reads an empty list as all accounts."""
    empty_portfolio = (await data.client.post("/api/v1/portfolios", json={"name": "Empty", "base_currency": "USD"}, headers=data.headers)).json()["data"]["id"]
    unlimited = data.token
    await data.limit_to(data.account_a)
    limited = data.token
    passed: list[Any] = []
    original = AnalyticsService.get_summary

    async def record(self: AnalyticsService, **arguments: Any) -> Any:
        passed.append(arguments["request"].filter_config.account_ids)
        return await original(self, **arguments)

    with patch.object(AnalyticsService, "get_summary", record):
        for data.token in (unlimited, limited):
            for arguments in ({}, {"account_id": data.account_a}, {"account_id": data.account_b}, {"portfolio_id": empty_portfolio}):
                await data.report(**arguments)

    allowed = [uuid.UUID(data.account_a)]
    assert passed == [None, allowed, [uuid.UUID(data.account_b)], None, allowed, allowed]


async def test_cached_figures_of_the_page_and_of_limited_tokens_stay_apart(data: _Data) -> None:
    await _add_trades(data)
    stored: dict[str, str] = {}

    async def get(_self: CacheService, key: str) -> str | None:
        return stored.get(key)

    async def put(_self: CacheService, key: str, value: str, ttl: int) -> None:
        del ttl
        stored[key] = value

    with patch.object(CacheService, "get", get), patch.object(CacheService, "set", put):
        before = await data.page()
        assert stored
        await data.limit_to(data.account_a)
        first, cached = await data.report(), await data.report()
        assert first == cached
        assert (Decimal(first["summary"]["total_pnl"]), first["summary"]["total_trades"]) == (96, 6)
        await data.limit_to(data.account_b)
        assert Decimal((await data.report())["summary"]["total_pnl"]) == 500
        assert await data.page() == before
        assert Decimal(before["total_pnl"]) == 596


async def test_report_includes_trades_that_the_cached_figures_miss(data: _Data) -> None:
    await _add_trades(data)
    stale = (await data.report())["summary"]

    async def get(_self: CacheService, _key: str) -> str | None:
        return AnalyticsSummary.model_validate({**stale, "equity_curve": [], "drawdown_curve": []}).model_dump_json()

    await data.add(data.account_a, "NEW", "10", "2026-04-03T00:00:00+00:00")
    with patch.object(CacheService, "get", get):
        assert Decimal((await data.page())["total_pnl"]) == 596
        report = await data.report()

    assert (Decimal(report["summary"]["total_pnl"]), report["summary"]["total_trades"]) == (606, stale["total_trades"] + 1)
    assert sum(Decimal(entry["pnl"]) for entry in report["by_month"]) == 606


async def test_merged_spread_is_listed_as_combo(data: _Data) -> None:
    await data.add(data.account_a, "SPY", "30", "2026-03-31T00:00:00+00:00", asset_class=AssetClass.OPTION, is_combo=True)

    assert [entry["asset_class"] for entry in (await data.report())["by_asset_class"]] == ["COMBO"]
