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
"""Tests for the permissions of a token, on both MCP transports."""

import asyncio
import uuid
from functools import partial
from typing import Any
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from app.api.mcp import _ACTIVE_STREAMS, _TOOL_REGISTRY
from app.core.token_permissions import PERMISSION_LABELS, REQUIRED_PERMISSIONS, TokenPermission
from tests.mcp_helpers import ALL_PERMISSIONS, TOKENS_URL, call, call_legacy, create_token, rpc, tool_names, without
from tests.test_pat_api import _register_and_login

pytestmark = pytest.mark.integration

_FREE = {"list_accounts", "list_portfolios", "get_metadata_schema", "get_taxonomy", "get_annotation_definition"}
_TOOLS: dict[str, set[str]] = {
    "trades:read": {"search_trades_advanced", "get_trade", "get_trade_attachments", "get_trade_legs"},
    "trades:document": {
        "sync_trade_metadata",
        "add_trade_note",
        "update_trade_note",
        "delete_trade_note",
        "update_trade_journal",
        "link_trade_playbook",
    },
    "trades:edit": {"close_trade", "edit_trade_leg"},
    "checkins:read": {"list_checkins", "get_checkin"},
    "checkins:write": {"sync_checkin_metadata"},
    "playbooks:read": {"list_strategy_playbooks", "get_strategy_playbook", "get_playbook_attachments"},
    "playbooks:write": {"create_strategy_playbook", "update_strategy_playbook", "sync_playbook_metadata"},
    "tags:write": {
        "create_taxonomy",
        "update_taxonomy",
        "delete_taxonomy",
        "create_annotation_definition",
        "update_annotation_definition",
        "delete_annotation_definition",
    },
    "reports:read": {"get_performance_report"},
    "import:run": {"import_from_broker"},
}
_DESTRUCTIVE = {
    "update_trade_note",
    "update_trade_journal",
    "update_strategy_playbook",
    "update_taxonomy",
    "update_annotation_definition",
    "delete_trade_note",
    "delete_taxonomy",
    "delete_annotation_definition",
    "close_trade",
    "edit_trade_leg",
    "sync_trade_metadata",
}


def test_every_tool_names_its_permission() -> None:
    assert {name: tool["permission"] for name, tool in _TOOL_REGISTRY.items()} == {
        **dict.fromkeys(_FREE, None),
        **{name: permission for permission, names in _TOOLS.items() for name in names},
    }


def test_every_permission_has_a_label_and_a_tool() -> None:
    assert set(PERMISSION_LABELS) == set(TokenPermission) == set(_TOOLS)


async def test_every_tool_says_whether_it_reads_or_changes(client: AsyncClient) -> None:
    token = (await create_token(client, await _register_and_login(client)))["token"]
    listed = (await rpc(client, token, "tools/list")).json()["result"]["tools"]

    hints = {tool["name"]: tool["annotations"] for tool in listed}
    assert set(hints) == _FREE.union(*_TOOLS.values())
    reading = _FREE.union(*(names for permission, names in _TOOLS.items() if permission.endswith(":read")))
    for name, hint in hints.items():
        assert hint == ({"readOnlyHint": True} if name in reading else {"readOnlyHint": False, "destructiveHint": name in _DESTRUCTIVE}), name


@pytest.mark.parametrize("permission", ALL_PERMISSIONS)
async def test_tools_need_their_permission_on_both_transports(client: AsyncClient, permission: str) -> None:
    headers = await _register_and_login(client)
    needed = REQUIRED_PERMISSIONS.get(TokenPermission(permission))
    allowed = await create_token(client, headers, [permission, *([needed] if needed else [])])
    refused = await create_token(client, headers, without(permission))

    assert await tool_names(client, allowed["token"]) == _FREE | _TOOLS[permission] | (_TOOLS[needed] if needed else set())
    assert not await tool_names(client, refused["token"]) & _TOOLS[permission]

    for name in _TOOLS[permission]:
        for created, is_refused in ((allowed, False), (refused, True)):
            # Without arguments no tool changes anything. A permitted one answers or complains about the arguments.
            for answer in (await call(client, created["token"], name), await call_legacy(client, created, name)):
                message = str(answer.get("message", ""))
                assert ("lacks the permission" in message) is is_refused, (name, message)
                if is_refused:
                    assert answer["code"] == -32602
                    assert permission in message and PERMISSION_LABELS[TokenPermission(permission)] in message and "Settings" in message


async def test_free_tools_work_for_every_token_on_both_transports(client: AsyncClient) -> None:
    created = await create_token(client, await _register_and_login(client), ["reports:read"])

    assert await tool_names(client, created["token"]) == _FREE | {"get_performance_report"}
    for caller in (partial(call, client, created["token"]), partial(call_legacy, client, created)):
        assert await caller("list_accounts") == {"accounts": []}
        assert await caller("list_portfolios") == {"portfolios": []}
        schema = await caller("get_metadata_schema")
        assert schema["taxonomies"] and schema["annotation_definitions"]
        taxonomy, definition = schema["taxonomies"][0], schema["annotation_definitions"][0]
        assert (await caller("get_taxonomy", {"taxonomy_id": taxonomy["id"]}))["name"] == taxonomy["name"]
        assert (await caller("get_annotation_definition", {"annotation_definition_id": definition["id"]}))["name"] == definition["name"]


async def test_unknown_tool_is_told_apart_from_a_missing_permission(client: AsyncClient) -> None:
    token = (await create_token(client, await _register_and_login(client), ["reports:read"]))["token"]

    assert (await call(client, token, "no_such_tool"))["code"] == -32601


async def test_refused_call_changes_nothing(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    writer = await create_token(client, headers)
    reader = await create_token(client, headers, without("playbooks:write"))
    playbook = await call(client, writer["token"], "create_strategy_playbook", {"name": "Breakout"})

    answer = await call(client, reader["token"], "update_strategy_playbook", {"playbook_id": playbook["playbook_id"], "name": "Changed"})

    assert "playbooks:write" in answer["message"]
    assert (await call(client, reader["token"], "get_strategy_playbook", {"playbook_id": playbook["playbook_id"]}))["name"] == "Breakout"


async def test_withdrawn_and_added_permissions_apply_from_the_next_call(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    created = await create_token(client, headers, ["playbooks:read"])

    async def set_scopes(*scopes: str) -> None:
        assert (await client.patch(f"{TOKENS_URL}/{created['id']}", json={"scopes": scopes}, headers=headers)).status_code == 200

    assert await call(client, created["token"], "list_strategy_playbooks") == {"playbooks": []}
    await set_scopes("reports:read")
    assert "playbooks:read" in (await call(client, created["token"], "list_strategy_playbooks"))["message"]
    await set_scopes("playbooks:read", "playbooks:write")
    assert (await call(client, created["token"], "create_strategy_playbook", {"name": "Breakout"}))["name"] == "Breakout"


async def test_stream_carries_answers_only_for_the_token_that_opened_it(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    first = await create_token(client, headers)
    second = await create_token(client, headers, ["reports:read"])
    session_id = "chosen-by-the-client"
    queue: asyncio.Queue[str] = asyncio.Queue()
    stream: tuple[Any, asyncio.Queue[str]] = (uuid.UUID(first["id"]), queue)
    _ACTIVE_STREAMS[session_id] = stream
    try:
        posted = await rpc(client, second["token"], "ping", url=f"/mcp/messages?session_id={session_id}")
        assert posted.status_code == 403
        for created in (first, second):
            opened = await client.get(f"/mcp/sse?session_id={session_id}", headers={"Authorization": f"Bearer {created['token']}"})
            assert opened.status_code == 400
        assert _ACTIVE_STREAMS[session_id] is stream and queue.empty()
        assert (await rpc(client, first["token"], "ping", url=f"/mcp/messages?session_id={session_id}")).status_code == 202
        assert "pong" in queue.get_nowait()
    finally:
        _ACTIVE_STREAMS.pop(session_id, None)
    assert (await rpc(client, first["token"], "ping", url="/mcp/messages?session_id=closed")).status_code == 400


async def test_opened_stream_belongs_to_its_token(client: AsyncClient) -> None:
    """The endpoint itself registers the token, not only the user."""
    created = await create_token(client, await _register_and_login(client))
    registered: dict[str, Any] = {}

    class _Streams(dict[str, Any]):
        def __setitem__(self, key: str, value: Any) -> None:
            registered[key] = value
            super().__setitem__(key, value)

    with patch("app.api.mcp._ACTIVE_STREAMS", _Streams()):
        opened = await client.get("/mcp/sse?session_id=mine", headers={"Authorization": f"Bearer {created['token']}", "x-test-no-sse-keepalive": "true"})
    assert opened.status_code == 200
    assert registered["mine"][0] == uuid.UUID(created["id"])
