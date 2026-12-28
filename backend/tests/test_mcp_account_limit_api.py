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
"""Tests for MCP tools with a token that is limited to some accounts."""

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
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.logical_execution import EXECUTION_ORIGIN_MANUAL, LogicalExecution
from app.models.trade import AssetClass, Direction, Trade
from app.models.trade_note import TradeNote
from app.repositories.account_repository import AccountRepository
from app.services.cache_service import CacheService
from tests.mcp_helpers import call, call_legacy, create_token
from tests.test_mcp_api import _create_portfolio_and_account, _create_trade
from tests.test_pat_api import _register_and_login

pytestmark = pytest.mark.integration

_OPENED = datetime(2026, 8, 1, tzinfo=UTC)
_CLOSED = "2026-08-02T15:00:00Z"


@dataclass
class _Data:
    client: AsyncClient
    session: AsyncSession
    headers: dict[str, str]
    user_id: uuid.UUID
    portfolio_a: str
    account_a: str
    trade_a: str
    portfolio_b: str
    account_b: str
    trade_b: str
    note_b: str
    limited: dict[str, Any]
    unlimited: dict[str, Any]

    async def as_limited(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return await call(self.client, self.limited["token"], name, arguments)

    async def as_unlimited(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return await call(self.client, self.unlimited["token"], name, arguments)

    async def rows(self) -> list[Any]:
        """Return every column of all trades, legs and notes of the user."""
        await self.session.flush()
        tables = [Trade.__table__, LogicalExecution.__table__, TradeNote.__table__]
        return [
            [dict(row._mapping) for row in (await self.session.execute(select(table).where(table.c.user_id == self.user_id).order_by(table.c.id))).all()]
            for table in tables
        ]


@pytest_asyncio.fixture()
async def data(client: AsyncClient, db_session: AsyncSession) -> AsyncGenerator[_Data]:
    headers = await _register_and_login(client)
    user_id = uuid.UUID((await client.get("/api/v1/users/me", headers=headers)).json()["data"]["id"])
    portfolio_a, account_a = await _create_portfolio_and_account(client, headers, "A")
    portfolio_b, account_b = await _create_portfolio_and_account(client, headers, "B")
    trade_a = await _create_trade(client, headers, portfolio_a, account_a, symbol="AAPL", opened_at=_OPENED)
    trade_b = await _create_trade(client, headers, portfolio_b, account_b, symbol="AAPL", opened_at=_OPENED)
    limited = await create_token(client, headers, account_ids=[account_a])
    unlimited = await create_token(client, headers)
    note = await call(client, unlimited["token"], "add_trade_note", {"trade_id": trade_b, "content": "private"})
    yield _Data(client, db_session, headers, user_id, portfolio_a, account_a, trade_a, portfolio_b, account_b, trade_b, note["note_id"], limited, unlimited)


async def test_search_lists_and_portfolios_show_only_allowed_accounts(data: _Data) -> None:
    await data.session.execute(update(Trade).where(Trade.id == uuid.UUID(data.trade_a)).values(journal="mine"))
    without_account = await _create_trade(data.client, data.headers, data.portfolio_a, data.account_a, symbol="NOAC", opened_at=_OPENED)
    await data.session.execute(update(Trade).where(Trade.id == uuid.UUID(without_account)).values(account_id=None))

    found = await data.as_limited("search_trades_advanced")
    assert ([trade["id"] for trade in found["trades"]], found["total"]) == ([data.trade_a], 1)
    assert (await data.as_unlimited("search_trades_advanced"))["total"] == 3
    in_other_portfolio = await data.as_limited("search_trades_advanced", {"portfolio_id": data.portfolio_b})
    assert (in_other_portfolio["trades"], in_other_portfolio["total"]) == ([], 0)
    assert "not found" in (await data.as_limited("get_trade", {"trade_id": without_account}))["message"]

    assert [account["id"] for account in (await data.as_limited("list_accounts"))["accounts"]] == [data.account_a]
    assert (await data.as_limited("list_accounts", {"portfolio_id": data.portfolio_b}))["accounts"] == []
    assert [portfolio["id"] for portfolio in (await data.as_limited("list_portfolios"))["portfolios"]] == [data.portfolio_a]
    assert len((await data.as_unlimited("list_portfolios"))["portfolios"]) >= 2


async def test_portfolio_of_an_inactive_allowed_account_is_listed(data: _Data) -> None:
    await data.session.execute(update(Account).where(Account.id == uuid.UUID(data.account_a)).values(is_active=False))

    assert (await data.as_limited("list_accounts"))["accounts"] == []
    assert [portfolio["id"] for portfolio in (await data.as_limited("list_portfolios"))["portfolios"]] == [data.portfolio_a]


async def test_ids_outside_the_limit_answer_like_unknown_ids_on_both_transports(data: _Data) -> None:
    playbook = await data.as_unlimited("create_strategy_playbook", {"name": "Breakout"})
    (leg_b,) = (await data.as_unlimited("get_trade_legs", {"trade_id": data.trade_b}))["legs"]
    (contract,) = (await data.as_unlimited("get_trade_legs", {"trade_id": data.trade_b}))["open_contracts"]
    prices = [{"contract": contract["contract"], "price": 1}]
    calls: list[tuple[str, dict[str, Any], str]] = [
        ("get_trade", {"trade_id": data.trade_b}, data.trade_b),
        ("get_trade_attachments", {"trade_id": data.trade_b}, data.trade_b),
        ("get_trade_legs", {"trade_id": data.trade_b}, data.trade_b),
        ("sync_trade_metadata", {"trade_ids": [data.trade_b], "journal": "overwritten"}, data.trade_b),
        ("add_trade_note", {"trade_id": data.trade_b, "content": "intruder"}, data.trade_b),
        ("update_trade_note", {"trade_id": data.trade_b, "note_id": data.note_b, "content": "intruder"}, data.trade_b),
        ("update_trade_note", {"trade_id": data.trade_b, "note_id": data.note_b, "content": "intruder"}, data.note_b),
        ("update_trade_note", {"trade_id": data.trade_a, "note_id": data.note_b, "content": "intruder"}, data.note_b),
        ("delete_trade_note", {"trade_id": data.trade_b, "note_id": data.note_b}, data.note_b),
        ("update_trade_journal", {"trade_id": data.trade_b, "text": "overwritten"}, data.trade_b),
        ("update_trade_journal", {"trade_id": data.trade_b, "text": "overwritten", "mode": "append"}, data.trade_b),
        ("link_trade_playbook", {"trade_id": data.trade_b, "playbook_id": playbook["playbook_id"]}, data.trade_b),
        ("close_trade", {"trade_id": data.trade_b, "prices": prices, "closed_at": _CLOSED}, data.trade_b),
        ("close_trade", {"trade_id": data.trade_a, "closing_trade_ids": [data.trade_b]}, data.trade_b),
        ("edit_trade_leg", {"leg_id": leg_b["id"], "price": 1}, leg_b["id"]),
        ("import_from_broker", {"account_id": data.account_b}, data.account_b),
        ("get_performance_report", {"portfolio_id": data.portfolio_b}, data.portfolio_b),
        ("get_performance_report", {"portfolio_id": data.portfolio_a, "account_id": data.account_b}, data.account_b),
        ("search_trades_advanced", {"portfolio_id": data.portfolio_b}, data.portfolio_b),
        ("list_accounts", {"portfolio_id": data.portfolio_b}, data.portfolio_b),
    ]
    before = await data.rows()
    for name, arguments, given_id in calls:
        unknown_id = str(uuid.uuid4())
        unknown_arguments = json.loads(json.dumps(arguments).replace(given_id, unknown_id))
        for outside, unknown in (
            (await data.as_limited(name, arguments), await data.as_limited(name, unknown_arguments)),
            (await call_legacy(data.client, data.limited, name, arguments), await call_legacy(data.client, data.limited, name, unknown_arguments)),
        ):
            assert json.dumps(outside).replace(given_id, unknown_id) == json.dumps(unknown), name
            assert outside in ({"updated_count": 0}, {"accounts": []}) or outside.get("total") == 0 or "not found" in outside["message"], (name, outside)
    assert await data.rows() == before


async def test_metadata_is_written_only_to_allowed_trades(data: _Data) -> None:
    answer = await data.as_limited("sync_trade_metadata", {"trade_ids": [data.trade_a, data.trade_b], "journal": "new"})

    assert answer == {"updated_count": 1}
    journals = {trade.id: trade.journal for trade in (await data.session.execute(select(Trade.id, Trade.journal).where(Trade.user_id == data.user_id))).all()}
    assert journals == {uuid.UUID(data.trade_a): "new", uuid.UUID(data.trade_b): None}


async def test_allowed_trade_can_be_documented(data: _Data) -> None:
    note = await data.as_limited("add_trade_note", {"trade_id": data.trade_a, "content": "note"})
    await data.as_limited("update_trade_note", {"trade_id": data.trade_a, "note_id": note["note_id"], "content": "changed"})
    await data.as_limited("update_trade_journal", {"trade_id": data.trade_a, "text": "journal"})
    trade = await data.as_limited("get_trade", {"trade_id": data.trade_a})
    assert ([item["content"] for item in trade["quick_notes"]], trade["journal"]) == (["changed"], "journal")
    assert await data.as_limited("delete_trade_note", {"trade_id": data.trade_a, "note_id": note["note_id"]}) == {"deleted": True}


async def test_shared_data_is_not_limited(data: _Data) -> None:
    playbook = await data.as_limited("create_strategy_playbook", {"name": "Shared"})
    assert (await data.as_unlimited("get_strategy_playbook", {"playbook_id": playbook["playbook_id"]}))["name"] == "Shared"


async def test_tag_in_use_elsewhere_is_refused_without_numbers(data: _Data) -> None:
    tag = await data.as_limited("create_taxonomy", {"name": "Swing", "scope": "trades,checkins", "color_hex": "#10B981"})
    assert "taxonomy_id" in tag, tag
    await data.as_unlimited("sync_trade_metadata", {"trade_ids": [data.trade_b], "taxonomy_ids": [tag["taxonomy_id"]]})

    for answer in (
        await data.as_limited("update_taxonomy", {"taxonomy_id": tag["taxonomy_id"], "scope": "checkins"}),
        await data.as_unlimited("update_taxonomy", {"taxonomy_id": tag["taxonomy_id"], "scope": "checkins"}),
    ):
        assert answer["message"] == "Cannot remove a scope that is currently in use"


async def _add_leg(data: _Data, account_id: str | None, trade_id: str | None, *, closes: bool) -> uuid.UUID:
    leg = LogicalExecution(
        user_id=data.user_id,
        account_id=uuid.UUID(account_id) if account_id else None,
        trade_id=uuid.UUID(trade_id) if trade_id else None,
        origin=EXECUTION_ORIGIN_MANUAL,
        symbol="AAPL",
        direction=Direction.SHORT if closes else Direction.LONG,
        asset_class=AssetClass.EQUITY,
        quantity=Decimal(4),
        price=Decimal(120),
        currency="USD",
        multiplier=1,
        executed_at=datetime(2026, 8, 1, 12, tzinfo=UTC),
        open_close="C" if closes else "O",
    )
    data.session.add(leg)
    await data.session.flush()
    return leg.id


_CHANGING_COLUMNS = {"id", "created_at", "updated_at"}


async def _stored_after(data: _Data, token: str, name: str, arguments: dict[str, Any]) -> tuple[Any, Any, Any]:
    """Preview and apply a change, return the answers and stored rows, and undo it."""
    savepoint = await data.session.begin_nested()
    preview = await call(data.client, token, name, arguments)
    applied = await call(data.client, token, name, {**arguments, "confirm": preview["confirm"]})
    assert applied["applied"] is True, applied
    rows = [[{key: value for key, value in row.items() if key not in _CHANGING_COLUMNS} for row in table] for table in await data.rows()]
    await savepoint.rollback()
    data.session.expire_all()
    # New legs get a new id with each run.
    known = {str(row["id"]) for row in (await data.rows())[1]}
    for answer in (preview, applied):
        for leg in answer["after"]["legs"]:
            leg["id"] = leg["id"] if leg["id"] in known else "new"
    return preview, applied["after"], [sorted(table, key=str) for table in rows]


@pytest.mark.parametrize("leg_without_account", [False, True])
async def test_results_do_not_depend_on_the_limit(data: _Data, leg_without_account: bool) -> None:
    """Also with a leg without an account, executions without a trade, and a second trade of the contract."""
    partial_close = await _add_leg(data, None if leg_without_account else data.account_a, data.trade_a, closes=True)
    await _add_leg(data, data.account_a, None, closes=False)
    second = await _create_trade(data.client, data.headers, data.portfolio_a, data.account_a, symbol="AAPL", opened_at=_OPENED)
    await data.session.flush()

    legs = await data.as_limited("get_trade_legs", {"trade_id": data.trade_a})
    assert legs == await data.as_unlimited("get_trade_legs", {"trade_id": data.trade_a})
    assert len(legs["legs"]) == 2 and len(legs["unlinked_executions"]) == 1 and legs["not_closable_reason"] is None
    (contract,) = legs["open_contracts"]
    assert Decimal(contract["open_quantity"] if "open_quantity" in contract else contract["quantity"]) == 6

    close = {"trade_id": data.trade_a, "prices": [{"contract": contract["contract"], "price": 110}], "closed_at": _CLOSED}
    edit = {"leg_id": str(partial_close), "price": 130}
    for name, arguments in (("close_trade", close), ("edit_trade_leg", edit)):
        limited = await _stored_after(data, data.limited["token"], name, arguments)
        assert limited == await _stored_after(data, data.unlimited["token"], name, arguments)
        if name == "close_trade":
            assert any(second in warning for warning in limited[0]["warnings"])


async def test_leg_of_an_allowed_account_does_not_open_a_trade_outside_the_limit(data: _Data) -> None:
    leg_id = await _add_leg(data, data.account_a, data.trade_b, closes=True)
    before = await data.rows()

    answer = await data.as_limited("edit_trade_leg", {"leg_id": str(leg_id), "price": 1})

    assert (answer["code"], answer["message"]) == (-32602, f"Leg {leg_id} not found.")
    assert "confirm" in await data.as_unlimited("edit_trade_leg", {"leg_id": str(leg_id), "price": 1})
    assert await data.rows() == before


async def test_trade_outside_the_limit_is_not_named_in_a_warning(data: _Data) -> None:
    await _add_leg(data, data.account_a, data.trade_b, closes=False)
    (contract,) = (await data.as_limited("get_trade_legs", {"trade_id": data.trade_a}))["open_contracts"]
    close = {"trade_id": data.trade_a, "prices": [{"contract": contract["contract"], "price": 110}], "closed_at": _CLOSED}

    preview = await data.as_limited("close_trade", close)

    assert preview["confirm"] and data.trade_b not in json.dumps(preview)
    assert preview["warnings"] == (await data.as_unlimited("close_trade", close))["warnings"]


async def test_edit_of_a_leg_without_an_account_waits_for_an_import_and_clears_cached_figures(data: _Data) -> None:
    leg_id = await _add_leg(data, None, data.trade_a, closes=True)
    edit = {"leg_id": str(leg_id), "price": 130}
    preview = await data.as_limited("edit_trade_leg", edit)

    with (
        patch.object(AccountRepository, "lock_by_id", autospec=True) as lock,
        patch.object(CacheService, "invalidate_portfolio", autospec=True) as invalidate,
    ):
        assert (await data.as_limited("edit_trade_leg", {**edit, "confirm": preview["confirm"]}))["applied"] is True

    assert [call_.args[1:] for call_ in lock.await_args_list][0] == (uuid.UUID(data.account_a), data.user_id, None)
    assert invalidate.await_args.args[1:] == (uuid.UUID(data.portfolio_a), data.user_id)
