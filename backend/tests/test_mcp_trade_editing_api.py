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

"""Transport and permission tests for the MCP tools that change trades."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_pat, mark_pat_hash
from app.models.pat import PersonalAccessToken
from app.services.audit_service import AuditEventService
from tests.mcp_helpers import EXISTING_TOKEN_PERMISSIONS, call, call_legacy, create_token, tool_names
from tests.test_mcp_api import _create_portfolio_and_account, _create_trade
from tests.test_pat_api import _register_and_login

pytestmark = pytest.mark.integration

_MCP_URL = "/mcp"


async def _token(client: AsyncClient, headers: dict[str, str], *, can_edit: bool = False) -> str:
    created = await create_token(client, headers, [*EXISTING_TOKEN_PERMISSIONS, *(["trades:edit"] if can_edit else [])])
    return str(created["token"])


async def _rpc(client: AsyncClient, url: str, token: str, method: str, params: dict[str, Any] | None = None) -> Any:
    return await client.post(
        url,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={"Authorization": f"Bearer {token}"},
    )


async def _open_trade(client: AsyncClient, headers: dict[str, str]) -> str:
    portfolio_id, account_id = await _create_portfolio_and_account(client, headers, uuid.uuid4().hex[:6])
    return await _create_trade(client, headers, portfolio_id, account_id, symbol="AAPL", opened_at=datetime(2026, 8, 1, tzinfo=UTC))


async def test_read_only_token_gets_legs_but_cannot_change_trades(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    trade_id = await _open_trade(client, headers)
    created = await create_token(client, headers, ["trades:read"])

    names = await tool_names(client, created["token"])
    assert "get_trade_legs" in names and not names & {"close_trade", "edit_trade_leg"}
    for caller in (partial(call, client, created["token"]), partial(call_legacy, client, created)):
        legs = await caller("get_trade_legs", {"trade_id": trade_id})
        assert [leg["quantity"] for leg in legs["legs"]] == ["10"]
        for name, arguments in (("close_trade", {"trade_id": trade_id}), ("edit_trade_leg", {"leg_id": legs["legs"][0]["id"], "price": 1})):
            assert "trades:edit" in (await caller(name, arguments))["message"]
        assert await caller("get_trade_legs", {"trade_id": trade_id}) == legs


@pytest.mark.parametrize("state", ["unknown", "missing", "revoked", "expired"])
async def test_invalid_token_is_refused_with_401(client: AsyncClient, db_session: AsyncSession, state: str) -> None:
    headers = await _register_and_login(client)
    token = await _token(client, headers, can_edit=True)
    row = (await db_session.execute(select(PersonalAccessToken).where(PersonalAccessToken.token_hash == mark_pat_hash(hash_pat(token))))).scalar_one()
    if state == "revoked":
        row.is_revoked = True
    if state == "expired":
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db_session.flush()
    auth = {} if state == "missing" else {"Authorization": f"Bearer {'nope' if state == 'unknown' else token}"}

    response = await client.post(_MCP_URL, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=auth)

    assert response.status_code == 401


async def test_separate_endpoint_is_gone(client: AsyncClient) -> None:
    token = await _token(client, await _register_and_login(client), can_edit=True)

    assert (await _rpc(client, "/mcp/trade-editing", token, "tools/list")).status_code == 404


async def test_close_trade_over_mcp_previews_applies_and_audits_once(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    trade_id = await _open_trade(client, headers)
    token = await _token(client, headers, can_edit=True)

    async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        response = (await _rpc(client, _MCP_URL, token, "tools/call", {"name": name, "arguments": arguments})).json()
        return response["error"] if "error" in response else json.loads(response["result"]["content"][0]["text"])

    (contract,) = (await call("get_trade_legs", {"trade_id": trade_id}))["open_contracts"]
    arguments = {
        "trade_id": trade_id,
        "prices": [{"contract": contract["contract"], "price": 110.5}],
        "closed_at": "2026-08-02T15:00:00Z",
    }
    actions: list[str] = []
    original = AuditEventService.create_audit_event

    def record(self: AuditEventService, **fields: Any) -> dict[str, Any]:
        actions.append(fields["action"])
        return original(self, **fields)

    with patch.object(AuditEventService, "create_audit_event", record):
        preview = await call("close_trade", arguments)
        assert (preview["applied"], preview["after"]["pnl"]) == (False, "105")
        assert (await call("close_trade", {**arguments, "confirm": preview["confirm"]}))["applied"] is True

    assert [action for action in actions if action.startswith("trade.")] == ["trade.closed"]
    assert (await call("get_trade_legs", {"trade_id": trade_id}))["trade"]["pnl"] == "105"
    missing = await call("get_trade_legs", {"trade_id": str(uuid.uuid4())})
    assert (missing["code"], "not found" in missing["message"]) == (-32602, True)
    misspelled = await call("close_trade", {**arguments, "price": 1})
    assert misspelled["code"] == -32602


async def test_edit_trade_leg_over_mcp_previews_applies_and_audits_once(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    trade_id = await _open_trade(client, headers)
    token = await _token(client, headers, can_edit=True)
    (listed,) = (await client.get("/api/v1/settings/tokens", headers=headers)).json()["data"]

    async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        response = (await _rpc(client, _MCP_URL, token, "tools/call", {"name": name, "arguments": arguments})).json()
        return response["error"] if "error" in response else json.loads(response["result"]["content"][0]["text"])

    (leg,) = (await call("get_trade_legs", {"trade_id": trade_id}))["legs"]
    arguments = {"leg_id": leg["id"], "commission": 2.5}
    events: list[dict[str, Any]] = []
    original = AuditEventService.create_audit_event

    def record(self: AuditEventService, **fields: Any) -> dict[str, Any]:
        events.append(fields)
        return original(self, **fields)

    with patch.object(AuditEventService, "create_audit_event", record):
        preview = await call("edit_trade_leg", arguments)
        assert (preview["applied"], preview["after"]["commission"]) == (False, "2.5")
        assert (await call("edit_trade_leg", {**arguments, "confirm": preview["confirm"]}))["applied"] is True

    (event,) = [fields for fields in events if fields["action"] == "execution.updated"]
    assert str(event["resource_id"]) == leg["id"]
    assert (event["metadata"]["trade_id"], event["metadata"]["token_id"]) == (trade_id, listed["id"])
    assert (await call("get_trade_legs", {"trade_id": trade_id}))["trade"]["commission"] == "2.5"
    for refused in ({"leg_id": str(uuid.uuid4()), "price": 1}, {**arguments, "commission": -1}, {"leg_id": leg["id"]}):
        assert (await call("edit_trade_leg", refused))["code"] == -32602


async def test_trade_of_another_user_is_not_found_over_mcp(client: AsyncClient) -> None:
    trade_id = await _open_trade(client, await _register_and_login(client))
    token = await _token(client, await _register_and_login(client), can_edit=True)

    for name in ("get_trade_legs", "close_trade"):
        answer = (await _rpc(client, _MCP_URL, token, "tools/call", {"name": name, "arguments": {"trade_id": trade_id}})).json()
        assert (answer["error"]["code"], "not found" in answer["error"]["message"]) == (-32602, True)
