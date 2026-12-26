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
"""Helpers for tests that use the MCP connection with a token."""

import asyncio
import json
import uuid
from collections.abc import Collection
from typing import Any

from httpx import AsyncClient, Response

from app.api.mcp import _ACTIVE_STREAMS
from app.core.token_permissions import REQUIRED_PERMISSIONS, TokenPermission

TOKENS_URL = "/api/v1/settings/tokens"
ALL_PERMISSIONS = [permission.value for permission in TokenPermission]
EXISTING_TOKEN_PERMISSIONS = [
    "trades:read",
    "trades:document",
    "checkins:read",
    "checkins:write",
    "playbooks:read",
    "playbooks:write",
    "tags:write",
]
"""What a token from before the permissions gets, unless it could change trades."""


def without(permission: str) -> list[str]:
    """Return every permission that a token can have without the given one."""
    return [item.value for item in TokenPermission if item != permission and REQUIRED_PERMISSIONS.get(item) != permission]


async def create_token(
    client: AsyncClient,
    headers: dict[str, str],
    scopes: Collection[str] = ALL_PERMISSIONS,
    account_ids: Collection[str] | None = None,
) -> dict[str, Any]:
    """Create a token through the API and return the answer, with the plaintext value in ``token``."""
    body = {"name": "MCP", "scopes": list(scopes), "account_ids": None if account_ids is None else list(account_ids)}
    created = await client.post(TOKENS_URL, json=body, headers=headers)
    assert created.status_code == 201, created.text
    data: dict[str, Any] = created.json()["data"]
    return data


async def rpc(client: AsyncClient, token: str, method: str, params: dict[str, Any] | None = None, url: str = "/mcp") -> Response:
    return await client.post(
        url,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={"Authorization": f"Bearer {token}"},
    )


async def tool_names(client: AsyncClient, token: str) -> set[str]:
    return {tool["name"] for tool in (await rpc(client, token, "tools/list")).json()["result"]["tools"]}


async def call(client: AsyncClient, token: str, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call a tool over ``POST /mcp`` and return its decoded result, or the error object."""
    response = await rpc(client, token, "tools/call", {"name": name, "arguments": arguments or {}})
    assert response.status_code == 200, response.text
    return decoded(response.json())


async def call_legacy(client: AsyncClient, created: dict[str, Any], name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call a tool over the legacy transport, with an open stream of the token."""
    session_id = uuid.uuid4().hex
    queue: asyncio.Queue[str] = asyncio.Queue()
    _ACTIVE_STREAMS[session_id] = (uuid.UUID(created["id"]), queue)
    try:
        response = await rpc(client, created["token"], "tools/call", {"name": name, "arguments": arguments or {}}, f"/mcp/messages?session_id={session_id}")
        assert response.status_code == 202, response.text
        return decoded(json.loads(queue.get_nowait()))
    finally:
        _ACTIVE_STREAMS.pop(session_id, None)


def decoded(answer: dict[str, Any]) -> dict[str, Any]:
    if "error" in answer:
        error: dict[str, Any] = answer["error"]
        return error
    result: dict[str, Any] = json.loads(answer["result"]["content"][0]["text"])
    return result
