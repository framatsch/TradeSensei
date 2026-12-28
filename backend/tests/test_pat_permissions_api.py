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
"""Tests for creating and editing tokens with permissions and accounts."""

import asyncio
import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient
from sqlalchemy import Connection, delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from app.core.exceptions import PersonalAccessTokenInactiveError
from app.core.security import hash_pat, mark_pat_hash
from app.core.token_permissions import TokenPermission
from app.models.pat import PersonalAccessToken
from app.models.user import User
from app.schemas.pat import PatUpdateRequest
from app.services.audit_service import AuditEventService
from app.services.pat_service import PersonalAccessTokenService
from tests.mcp_helpers import EXISTING_TOKEN_PERMISSIONS, TOKENS_URL, call, create_token, rpc, tool_names
from tests.test_mcp_api import _create_portfolio_and_account, _create_trade
from tests.test_pat_api import _register_and_login

pytestmark = pytest.mark.integration

_READ_ONLY = ["trades:read", "checkins:read", "playbooks:read", "reports:read"]


async def _patch(client: AsyncClient, headers: dict[str, str], token_id: str, **changes: Any) -> dict[str, Any]:
    response = await client.patch(f"{TOKENS_URL}/{token_id}", json=changes, headers=headers)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


async def _stored(db_session: AsyncSession, token_id: str) -> PersonalAccessToken:
    stmt = select(PersonalAccessToken).where(PersonalAccessToken.id == uuid.UUID(token_id)).execution_options(populate_existing=True)
    return (await db_session.execute(stmt)).scalar_one()


async def test_token_without_stated_permissions_is_read_only(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    created = await client.post(TOKENS_URL, json={"name": "Plain"}, headers=headers)

    assert created.status_code == 201
    assert (created.json()["data"]["scopes"], created.json()["data"]["account_ids"]) == (_READ_ONLY, None)


async def test_list_shows_permissions_and_accounts_once(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    _, account_id = await _create_portfolio_and_account(client, headers, "A")
    await create_token(client, headers, ["trades:edit", "trades:read", "trades:edit"], [account_id, account_id])

    (listed,) = (await client.get(TOKENS_URL, headers=headers)).json()["data"]

    assert (listed["scopes"], listed["account_ids"]) == (["trades:read", "trades:edit"], [account_id])


@pytest.mark.parametrize(
    "change",
    [
        {"name": None},
        {"scopes": None},
        {"scopes": []},
        {"scopes": ["trades:delete"]},
        {"scopes": ["trades:edit"]},
        {"scopes": ["trades:document"]},
        {"scopes": ["checkins:write", "trades:read"]},
        {"scopes": ["playbooks:write"]},
        {"account_ids": []},
        {"account_ids": [str(uuid.uuid4())]},
        {"account_ids": "all"},
    ],
    ids=str,
)
async def test_invalid_permissions_and_accounts_are_refused(client: AsyncClient, change: dict[str, Any]) -> None:
    headers = await _register_and_login(client)
    created = await create_token(client, headers, _READ_ONLY)

    assert (await client.post(TOKENS_URL, json={"name": "New", **change}, headers=headers)).status_code == 422
    assert (await client.patch(f"{TOKENS_URL}/{created['id']}", json=change, headers=headers)).status_code == 422

    (listed,) = (await client.get(TOKENS_URL, headers=headers)).json()["data"]
    assert (listed["name"], listed["scopes"], listed["account_ids"]) == ("MCP", _READ_ONLY, None)


async def test_account_of_another_user_is_refused(client: AsyncClient) -> None:
    _, foreign_account = await _create_portfolio_and_account(client, await _register_and_login(client), "B")
    headers = await _register_and_login(client)
    created = await create_token(client, headers)

    assert (await client.post(TOKENS_URL, json={"name": "New", "account_ids": [foreign_account]}, headers=headers)).status_code == 422
    assert (await client.patch(f"{TOKENS_URL}/{created['id']}", json={"account_ids": [foreign_account]}, headers=headers)).status_code == 422


async def test_fields_that_are_not_sent_stay_and_null_removes_the_limit(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    _, account_id = await _create_portfolio_and_account(client, headers, "A")
    created = await create_token(client, headers, ["trades:read"], [account_id])

    renamed = await _patch(client, headers, created["id"], name="Renamed")
    assert (renamed["name"], renamed["scopes"], renamed["account_ids"]) == ("Renamed", ["trades:read"], [account_id])
    assert renamed["expires_at"] == created["expires_at"]
    widened = await _patch(client, headers, created["id"], account_ids=None)
    assert (widened["name"], widened["scopes"], widened["account_ids"]) == ("Renamed", ["trades:read"], None)


async def test_token_value_stays_valid_after_several_edits(client: AsyncClient, db_session: AsyncSession) -> None:
    headers = await _register_and_login(client)
    created = await create_token(client, headers, _READ_ONLY)
    # As stored by 1.28.1.
    row = await _stored(db_session, created["id"])
    row.token_hash = hash_pat(created["token"])
    await db_session.flush()
    assert (await rpc(client, created["token"], "ping")).status_code == 200

    for name in ("First", "Second", "Third"):
        await _patch(client, headers, created["id"], name=name)
        assert (await rpc(client, created["token"], "ping")).status_code == 200
        assert (await _stored(db_session, created["id"])).token_hash == mark_pat_hash(hash_pat(created["token"]))


async def test_older_version_finds_only_tokens_that_were_never_edited(client: AsyncClient, db_session: AsyncSession) -> None:
    """1.28.1 looks for the plain SHA-256 digest and answers 401 if there is no such row."""

    async def found_by_older_version(plain_token: str) -> bool:
        stmt = select(PersonalAccessToken.id).where(PersonalAccessToken.token_hash == hash_pat(plain_token))
        return (await db_session.execute(stmt)).scalar_one_or_none() is not None

    headers = await _register_and_login(client)
    created = await create_token(client, headers, ["reports:read"])
    assert not await found_by_older_version(created["token"])
    row = await _stored(db_session, created["id"])
    assert len(row.token_hash) == 64

    row.token_hash = hash_pat(created["token"])
    await db_session.flush()
    assert await found_by_older_version(created["token"])
    await _patch(client, headers, created["id"], name="Edited")
    assert not await found_by_older_version(created["token"])


async def test_marked_value_is_no_token(client: AsyncClient) -> None:
    created = await create_token(client, await _register_and_login(client))

    for value in (hash_pat(created["token"]), mark_pat_hash(hash_pat(created["token"]))):
        assert (await rpc(client, value, "ping")).status_code == 401


async def test_deleted_account_stays_in_the_limit_and_shows_nothing(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    portfolio_id, account_id = await _create_portfolio_and_account(client, headers, "A")
    other_portfolio, other_account = await _create_portfolio_and_account(client, headers, "B")
    await _create_trade(client, headers, other_portfolio, other_account, symbol="AAPL", opened_at=datetime(2026, 8, 1, tzinfo=UTC))
    created = await create_token(client, headers, ["trades:read", "trades:document"], [account_id])
    deleted = await client.delete(f"/api/v1/portfolios/{portfolio_id}/accounts/{account_id}", headers=headers)
    assert deleted.status_code == 204, deleted.text

    changed = await _patch(client, headers, created["id"], name="Renamed", scopes=["trades:read"], account_ids=[account_id])

    assert (changed["name"], changed["scopes"], changed["account_ids"]) == ("Renamed", ["trades:read"], [account_id])
    assert (await call(client, created["token"], "search_trades_advanced"))["total"] == 0
    assert await call(client, created["token"], "list_accounts") == {"accounts": []}
    assert await call(client, created["token"], "list_portfolios") == {"portfolios": []}


async def test_changing_trades_can_be_allowed_for_an_existing_token(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    portfolio_id, account_id = await _create_portfolio_and_account(client, headers, "A")
    trade_id = await _create_trade(client, headers, portfolio_id, account_id, symbol="AAPL", opened_at=datetime(2026, 8, 1, tzinfo=UTC))
    created = await create_token(client, headers, _READ_ONLY)
    (contract,) = (await call(client, created["token"], "get_trade_legs", {"trade_id": trade_id}))["open_contracts"]
    arguments = {"trade_id": trade_id, "prices": [{"contract": contract["contract"], "price": 110}], "closed_at": "2026-08-02T15:00:00Z"}
    assert "trades:edit" in (await call(client, created["token"], "close_trade", arguments))["message"]

    await _patch(client, headers, created["id"], scopes=[*_READ_ONLY, "trades:edit"])

    preview = await call(client, created["token"], "close_trade", arguments)
    assert (await call(client, created["token"], "close_trade", {**arguments, "confirm": preview["confirm"]}))["applied"] is True


async def test_agent_cannot_extend_its_rights(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    created = await create_token(client, headers, ["reports:read"])

    with_token = await client.patch(
        f"{TOKENS_URL}/{created['id']}", json={"scopes": ["trades:read"]}, headers={"Authorization": f"Bearer {created['token']}"}
    )

    assert with_token.status_code == 401
    assert (await client.get(TOKENS_URL, headers=headers)).json()["data"][0]["scopes"] == ["reports:read"]


async def test_token_that_cannot_be_edited(client: AsyncClient, db_session: AsyncSession) -> None:
    headers = await _register_and_login(client)
    revoked, expired, foreign = [await create_token(client, headers) for _ in range(3)]
    assert (await client.delete(f"{TOKENS_URL}/{revoked['id']}", headers=headers)).status_code == 204
    (await _stored(db_session, expired["id"])).expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db_session.flush()

    for created, user_headers, expected in (
        (revoked, headers, 409),
        (expired, headers, 409),
        (foreign, await _register_and_login(client), 404),
        ({"id": str(uuid.uuid4())}, headers, 404),
    ):
        answer = await client.patch(f"{TOKENS_URL}/{created['id']}", json={"name": "Changed"}, headers=user_headers)
        assert answer.status_code == expected
    assert {item["name"] for item in (await client.get(TOKENS_URL, headers=headers)).json()["data"]} == {"MCP"}


async def test_edit_writes_one_audit_entry_without_the_token(client: AsyncClient) -> None:
    headers = await _register_and_login(client)
    _, account_id = await _create_portfolio_and_account(client, headers, "A")
    created = await create_token(client, headers)
    events: list[dict[str, Any]] = []
    original = AuditEventService.create_audit_event

    def record(self: AuditEventService, **fields: Any) -> dict[str, Any]:
        event = original(self, **fields)
        events.append(event)
        return event

    with patch.object(AuditEventService, "create_audit_event", record):
        await _patch(client, headers, created["id"], scopes=["reports:read"], account_ids=[account_id])

    (event,) = [event for event in events if event["action"] == "pat.updated"]
    assert event["metadata"]["token_id"] == created["id"]
    assert (event["metadata"]["permissions"], event["metadata"]["accounts_limited"]) == (["reports:read"], True)
    assert created["token"] not in str(event) and account_id not in str(event)


@pytest.mark.parametrize("first", ["revoke", "edit"])
async def test_revoking_wins_over_editing_at_the_same_time(engine: object, setup_database: None, first: str) -> None:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    sessions = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    audit = PersonalAccessTokenService.build_audit_context(method="PATCH", path="/", ip_address=None, forwarded_for=None, user_agent=None)
    suffix = uuid.uuid4().hex[:8]
    async with sessions() as session:
        user = User(username=f"race_{suffix}", email=f"race_{suffix}@example.com", hashed_password="not-used-in-test")
        session.add(user)
        await session.flush()
        token, _ = await PersonalAccessTokenService(session).create_token(
            user_id=user.id,
            user_email=None,
            name="Race",
            expires_at=None,
            audit_context=audit,
            scopes=[TokenPermission.REPORTS_READ],
            account_ids=None,
        )
        await session.commit()

    async def run(action: str, session: AsyncSession) -> None:
        service = PersonalAccessTokenService(session)
        if action == "revoke":
            await service.revoke_token(user_id=user.id, user_email=None, token_id=token.id, audit_context=audit)
        else:
            await service.update_token(user_id=user.id, user_email=None, token_id=token.id, changes=PatUpdateRequest(name="Edited"), audit_context=audit)

    try:
        async with sessions() as holder, sessions() as waiter:
            # The waiting session has already seen the token as active.
            await waiter.get(PersonalAccessToken, token.id)
            await run(first, holder)
            second = asyncio.create_task(run("edit" if first == "revoke" else "revoke", waiter))
            await asyncio.sleep(0.2)
            assert not second.done()
            await holder.commit()
            if first == "revoke":
                with pytest.raises(PersonalAccessTokenInactiveError):
                    await second
            else:
                await second
            await waiter.commit()
        async with sessions() as session:
            stored = await session.get_one(PersonalAccessToken, token.id)
            assert (stored.is_revoked, stored.name) == (True, "Race" if first == "revoke" else "Edited")
    finally:
        async with sessions() as session:
            await session.execute(delete(User).where(User.id == user.id))
            await session.commit()


def _migration() -> ModuleType:
    (path,) = (Path(__file__).resolve().parents[1] / "alembic" / "versions").glob("c3d85a1f7e42_*.py")
    spec = importlib.util.spec_from_file_location("token_permissions_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@patch("app.core.database.async_session_factory", MagicMock(return_value=AsyncMock()))  # its own connection would wait for the changed table
async def test_migration_keeps_the_rights_of_existing_tokens(db_connection: AsyncConnection, client: AsyncClient, db_session: AsyncSession) -> None:
    """Runs the real migration down and up inside the transaction of the test."""
    migration = _migration()

    async def run(step: str) -> None:
        def execute(connection: Connection) -> None:
            with Operations.context(MigrationContext.configure(connection)):
                getattr(migration, step)()

        await db_connection.run_sync(execute)

    insert_as_older_version = text(
        "INSERT INTO personal_access_tokens (user_id, name, token_hash, can_edit_trades) VALUES (:user_id, :name, :token_hash, :can_edit_trades)"
    )
    headers = await _register_and_login(client)
    user_id = (await client.get("/api/v1/users/me", headers=headers)).json()["data"]["id"]
    limited = await create_token(client, headers, ["reports:read"])
    db_session.expunge_all()

    await run("downgrade")
    revoked = await db_connection.execute(text("SELECT is_revoked FROM personal_access_tokens WHERE id = :id"), {"id": limited["id"]})
    assert revoked.scalar_one() is True
    for name, can_edit in (("documents", False), ("edits", True)):
        await db_connection.execute(
            insert_as_older_version, {"user_id": user_id, "name": name, "token_hash": hash_pat(name), "can_edit_trades": can_edit}
        )
    await run("upgrade")

    listed = {item["name"]: item for item in (await client.get(TOKENS_URL, headers=headers)).json()["data"]}
    assert listed["documents"]["scopes"] == EXISTING_TOKEN_PERMISSIONS
    assert listed["edits"]["scopes"] == [*EXISTING_TOKEN_PERMISSIONS, "trades:edit"]
    assert listed["documents"]["account_ids"] is None and listed["edits"]["account_ids"] is None
    assert listed["MCP"]["is_revoked"] is True
    assert (await rpc(client, limited["token"], "ping")).status_code == 401
    assert "get_trade_legs" in await tool_names(client, "documents")
    assert await tool_names(client, "edits") - await tool_names(client, "documents") == {"close_trade", "edit_trade_leg"}

    with pytest.raises(IntegrityError, match="scopes"):
        async with db_connection.begin_nested():
            await db_connection.execute(insert_as_older_version, {"user_id": user_id, "name": "new", "token_hash": hash_pat("new"), "can_edit_trades": False})
    with pytest.raises(IntegrityError, match="scopes_not_empty"):
        async with db_connection.begin_nested():
            await db_connection.execute(text("UPDATE personal_access_tokens SET scopes = '{}' WHERE name = 'edits'"))
