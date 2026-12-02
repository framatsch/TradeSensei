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


"""Integration tests for ``DELETE /api/v1/users/me`` (confirmed self-deletion)."""

import io
import json
import logging
import uuid
from typing import Any
from unittest.mock import patch

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.user import User

_PASSWORD = "S3cureP@ss99"
_ME_URL = "/api/v1/users/me"
_TOKENS_URL = "/api/v1/settings/tokens"


async def _register(client: AsyncClient) -> dict[str, Any]:
    """Register and log in a throwaway local user."""
    suffix = str(uuid.uuid4())[:8]
    username = f"del_user_{suffix}"
    reg = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "email": f"del_{suffix}@example.com", "password": _PASSWORD},
    )
    assert reg.status_code == 201, reg.text
    login = await client.post("/api/v1/auth/token", data={"username": username, "password": _PASSWORD})
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    me = await client.get(_ME_URL, headers=headers)
    return {"headers": headers, "id": me.json()["data"]["id"], "username": username}


async def _delete(client: AsyncClient, headers: dict[str, str], body: dict[str, Any] | None) -> Response:
    """Send ``DELETE /users/me`` with an optional JSON body."""
    return await client.request("DELETE", _ME_URL, headers=headers, json=body)


async def _rows_referencing(db: AsyncSession, user_id: str) -> dict[str, int]:
    """Count rows per table whose ``user_id`` column equals ``user_id`` (plus the users row)."""
    tables = (
        (await db.execute(text("SELECT DISTINCT table_name FROM information_schema.columns WHERE table_schema = 'public' AND column_name = 'user_id'")))
        .scalars()
        .all()
    )
    counts: dict[str, int] = {}
    for table in tables:
        n = (await db.execute(text(f'SELECT count(*) FROM "{table}" WHERE user_id = :u'), {"u": user_id})).scalar_one()
        if n:
            counts[table] = n
    users = (await db.execute(text("SELECT count(*) FROM users WHERE id = :u"), {"u": user_id})).scalar_one()
    if users:
        counts["users"] = users
    return counts


def _capture_audit_logger() -> tuple[logging.Logger, logging.Handler, io.StringIO]:
    """Attach an in-memory handler to the ``audit`` logger for assertions."""
    audit_logger = logging.getLogger("audit")
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    audit_logger.addHandler(handler)
    audit_logger.setLevel(logging.INFO)
    audit_logger.propagate = False
    audit_logger.disabled = False
    return audit_logger, handler, stream


def _get_audit_payloads(stream: io.StringIO) -> list[dict[str, Any]]:
    """Parse JSON audit events from a captured logger stream."""
    payloads: list[dict[str, Any]] = []
    for line in stream.getvalue().splitlines():
        if line.strip().startswith("{") and '"logger":"audit"' in line:
            payloads.append(json.loads(line))
    return payloads


@pytest.mark.integration
async def test_delete_me_correct_password_removes_user_data_pat_and_cookie(client: AsyncClient, db_session: AsyncSession) -> None:
    """A correct password deletes everything (including account-less trades), rejects the PAT and expires the cookie."""
    user = await _register(client)
    headers = user["headers"]

    portfolio = await client.post("/api/v1/portfolios", json={"name": "P", "base_currency": "USD"}, headers=headers)
    assert portfolio.status_code == 201, portfolio.text
    pid = portfolio.json()["data"]["id"]
    account = await client.post(f"/api/v1/portfolios/{pid}/accounts", json={"name": "A", "broker": "TEST", "currency": "USD"}, headers=headers)
    assert account.status_code == 201, account.text
    aid = account.json()["data"]["id"]
    trade_with_account = await client.post(
        f"/api/v1/portfolios/{pid}/trades",
        json={
            "account_id": aid,
            "symbol": "AAPL",
            "direction": "LONG",
            "asset_class": "EQUITY",
            "quantity": "1",
            "entry_price": "100",
            "opened_at": "2026-01-10T10:00:00Z",
            "currency": "USD",
        },
        headers=headers,
    )
    assert trade_with_account.status_code == 201, trade_with_account.text
    trade_without_account = await client.post(
        f"/api/v1/portfolios/{pid}/trades",
        json={
            "symbol": "MSFT",
            "direction": "LONG",
            "asset_class": "EQUITY",
            "quantity": "2",
            "entry_price": "200",
            "opened_at": "2026-01-11T10:00:00Z",
            "currency": "USD",
        },
        headers=headers,
    )
    assert trade_without_account.status_code == 201, trade_without_account.text
    trade_ids = [
        uuid.UUID(trade_with_account.json()["data"]["id"]),
        uuid.UUID(trade_without_account.json()["data"]["id"]),
    ]

    playbook = await client.post("/api/v1/playbooks", json={"name": "PB", "description": "d"}, headers=headers)
    assert playbook.status_code == 201, playbook.text
    checkin = await client.post("/api/v1/checkins", json={"date": "2026-01-15", "notes": "bye"}, headers=headers)
    assert checkin.status_code == 201, checkin.text
    checkin_id = uuid.UUID(checkin.json()["data"]["id"])
    pat = await client.post(_TOKENS_URL, json={"name": "t", "expires_at": "2030-01-01T00:00:00Z"}, headers=headers)
    pat_token = pat.json()["data"]["token"]
    assert await _rows_referencing(db_session, user["id"])

    audit_logger, handler, stream = _capture_audit_logger()
    try:
        with patch("app.services.user_service.StorageService") as storage:
            res = await _delete(client, headers, {"password": _PASSWORD})
    finally:
        audit_logger.removeHandler(handler)

    assert res.status_code == 204, res.text
    set_cookie = res.headers.get("set-cookie", "")
    assert "refresh_token=" in set_cookie
    assert "Max-Age=0" in set_cookie or "expires=" in set_cookie.lower()
    storage.return_value.purge_user_objects.assert_called_once()

    events = _get_audit_payloads(stream)
    deleted_events = [e for e in events if e.get("action") == "user.deleted"]
    assert len(deleted_events) == 1
    assert deleted_events[0]["resource_id"] == user["id"]
    assert deleted_events[0]["metadata"] == {"provider": "local"}
    assert not any(e.get("resource_id") == "me" for e in events)

    assert await _rows_referencing(db_session, user["id"]) == {}
    remaining_trades = (await db_session.execute(text("SELECT id FROM trades WHERE id = ANY(:ids)"), {"ids": trade_ids})).fetchall()
    assert remaining_trades == []
    remaining_checkin = (await db_session.execute(text("SELECT id FROM daily_checkins WHERE id = :id"), {"id": checkin_id})).fetchone()
    assert remaining_checkin is None
    assert (await client.get(_ME_URL, headers=headers)).status_code == 401
    assert (await client.get(_ME_URL, headers={"Authorization": f"Bearer {pat_token}"})).status_code == 401


@pytest.mark.integration
async def test_delete_me_wrong_password_returns_403_and_keeps_session(client: AsyncClient) -> None:
    """A wrong password gives 403 INVALID_CREDENTIALS, emits one audit rejection, and keeps the account."""
    user = await _register(client)
    audit_logger, handler, stream = _capture_audit_logger()
    try:
        res = await _delete(client, user["headers"], {"password": "wrong-password"})
    finally:
        audit_logger.removeHandler(handler)

    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "INVALID_CREDENTIALS"
    assert (await client.get(_ME_URL, headers=user["headers"])).status_code == 200

    events = _get_audit_payloads(stream)
    rejected_events = [e for e in events if e.get("action") == "user.delete_rejected"]
    assert len(rejected_events) == 1
    assert rejected_events[0]["status_code"] == 403
    assert not any(e.get("action") == "error.forbidden" for e in events)


@pytest.mark.integration
@pytest.mark.parametrize("body", [None, {}])
async def test_delete_me_missing_body_or_password(client: AsyncClient, body: dict[str, Any] | None) -> None:
    """No body is a 422; an empty object is rejected as bad credentials. Nothing is deleted."""
    user = await _register(client)
    res = await _delete(client, user["headers"], body)
    assert res.status_code == (422 if body is None else 403)
    assert (await client.get(_ME_URL, headers=user["headers"])).status_code == 200


@pytest.mark.integration
async def test_delete_me_pat_bearer_returns_401_and_nothing_deleted(client: AsyncClient) -> None:
    """A PAT cannot delete the account; another user's data is unaffected."""
    user = await _register(client)
    other = await _register(client)
    pat = await client.post(_TOKENS_URL, json={"name": "t", "expires_at": "2030-01-01T00:00:00Z"}, headers=user["headers"])
    pat_token = pat.json()["data"]["token"]

    res = await _delete(client, {"Authorization": f"Bearer {pat_token}"}, {"password": _PASSWORD})

    assert res.status_code == 401
    assert (await client.get(_ME_URL, headers=user["headers"])).status_code == 200
    assert (await client.get(_ME_URL, headers=other["headers"])).status_code == 200


@pytest.mark.integration
async def test_delete_me_other_users_unaffected(client: AsyncClient, db_session: AsyncSession) -> None:
    """Deleting user A leaves user B's rows intact."""
    a = await _register(client)
    b = await _register(client)
    await client.post("/api/v1/portfolios", json={"name": "B", "base_currency": "USD"}, headers=b["headers"])
    before = await _rows_referencing(db_session, b["id"])

    with patch("app.services.user_service.StorageService"):
        assert (await _delete(client, a["headers"], {"password": _PASSWORD})).status_code == 204

    assert await _rows_referencing(db_session, b["id"]) == before


@pytest.mark.integration
async def test_delete_me_oauth_user_confirm_and_mismatch(client: AsyncClient, db_session: AsyncSession) -> None:
    """OAuth users require exact username confirmation (422 mismatch, 204 exact)."""
    suffix = str(uuid.uuid4())[:8]
    username = f"oauth_user_{suffix}"
    oauth_user = User(
        username=username,
        email=f"oauth_{suffix}@example.com",
        provider="google",
        provider_id=f"sub-{suffix}",
        hashed_password=None,
    )
    db_session.add(oauth_user)
    await db_session.flush()
    headers = {"Authorization": f"Bearer {create_access_token(oauth_user.id)}"}

    mismatch = await _delete(client, headers, {"confirm": username.upper()})
    assert mismatch.status_code == 422
    assert mismatch.json()["detail"]["code"] == "CONFIRMATION_MISMATCH"
    assert (await client.get(_ME_URL, headers=headers)).status_code == 200

    with patch("app.services.user_service.StorageService") as storage:
        ok = await _delete(client, headers, {"confirm": username})
    assert ok.status_code == 204
    set_cookie = ok.headers.get("set-cookie", "")
    assert "refresh_token=" in set_cookie
    assert "Max-Age=0" in set_cookie or "expires=" in set_cookie.lower()
    storage.return_value.purge_user_objects.assert_called_once_with(oauth_user.id)
    assert (await client.get(_ME_URL, headers=headers)).status_code == 401
