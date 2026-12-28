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

"""Integration tests for scheduled sync account settings and single-key updates."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.repositories.account_repository import AccountRepository
from app.schemas.account import AccountSettings, AccountUpdate
from app.services.account_service import AccountService

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _new_portfolio(client: AsyncClient, headers: dict[str, str]) -> str:
    resp = await client.post(
        "/api/v1/portfolios",
        json={"name": f"Sched-{uuid.uuid4().hex[:6]}", "base_currency": "USD"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["data"]["id"])


@pytest.mark.parametrize("account_type", ["manual", "generic"])
async def test_unsupported_brokers_reject_scheduled_sync_with_422(
    client: AsyncClient,
    primary_user: dict[str, Any],
    account_type: str,
) -> None:
    portfolio_id = await _new_portfolio(client, primary_user["headers"])
    base = f"/api/v1/portfolios/{portfolio_id}/accounts"

    create_resp = await client.post(
        base,
        json={"name": f"Bad {account_type}", "type": account_type, "settings": {"scheduled_sync_enabled": True}},
        headers=primary_user["headers"],
    )
    assert create_resp.status_code == 422

    ok_resp = await client.post(
        base,
        json={"name": f"Ok {account_type}", "type": account_type},
        headers=primary_user["headers"],
    )
    assert ok_resp.status_code == 201, ok_resp.text
    assert ok_resp.json()["data"]["settings"]["scheduled_sync_enabled"] is False
    account_id = ok_resp.json()["data"]["id"]

    patch_resp = await client.patch(
        f"{base}/{account_id}",
        json={"settings": {"scheduled_sync_enabled": True}},
        headers=primary_user["headers"],
    )
    assert patch_resp.status_code == 422


@pytest.mark.parametrize("account_type", ["ibkr", "schwab", "snaptrade"])
async def test_supported_brokers_default_off_and_accept_schedule(
    client: AsyncClient,
    primary_user: dict[str, Any],
    account_type: str,
) -> None:
    portfolio_id = await _new_portfolio(client, primary_user["headers"])
    base = f"/api/v1/portfolios/{portfolio_id}/accounts"

    resp = await client.post(
        base,
        json={"name": f"Sched {account_type}", "type": account_type},
        headers=primary_user["headers"],
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()["data"]
    assert created["settings"]["scheduled_sync_enabled"] is False
    assert created["settings"]["scheduled_sync_time"] == "07:00"
    assert created["settings"]["scheduled_sync_weekdays"] == [0, 1, 2, 3, 4]
    assert created["settings"]["scheduled_sync_lookback_days"] == 7

    patch_resp = await client.patch(
        f"{base}/{created['id']}",
        json={
            "settings": {
                "scheduled_sync_enabled": True,
                "scheduled_sync_time": "08:30",
                "scheduled_sync_weekdays": [0, 2, 4],
                "scheduled_sync_timezone": "Europe/Berlin",
                "scheduled_sync_lookback_days": 14,
            }
        },
        headers=primary_user["headers"],
    )
    assert patch_resp.status_code == 200, patch_resp.text
    s = patch_resp.json()["data"]["settings"]
    assert s["scheduled_sync_enabled"] is True
    assert s["scheduled_sync_time"] == "08:30"
    assert s["scheduled_sync_weekdays"] == [0, 2, 4]
    assert s["scheduled_sync_timezone"] == "Europe/Berlin"
    assert s["scheduled_sync_lookback_days"] == 14

    if account_type == "ibkr":
        change_type = await client.patch(
            f"{base}/{created['id']}",
            json={"type": "manual"},
            headers=primary_user["headers"],
        )
        assert change_type.status_code == 422


async def test_set_settings_key_preserves_concurrent_schedule_update(
    client: AsyncClient,
    primary_user: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    portfolio_id = await _new_portfolio(client, primary_user["headers"])
    resp = await client.post(
        f"/api/v1/portfolios/{portfolio_id}/accounts",
        json={"name": "ST Key Test", "type": "snaptrade"},
        headers=primary_user["headers"],
    )
    assert resp.status_code == 201, resp.text
    account_id = uuid.UUID(resp.json()["data"]["id"])
    user_id = uuid.UUID(primary_user["user_id"])

    await db_session.execute(text(f"SET LOCAL app.current_user_id = '{user_id}'"))  # noqa: S608
    # User updates schedule settings AFTER SnapTrade loaded the account row.
    await AccountService(db_session).update_account(
        account_id,
        AccountUpdate(
            settings=AccountSettings(
                scheduled_sync_enabled=True,
                scheduled_sync_time="09:15",
                scheduled_sync_weekdays=[1, 3],
                scheduled_sync_timezone="America/New_York",
                scheduled_sync_lookback_days=2,
            )
        ),
        user_id,
        uuid.UUID(portfolio_id),
    )

    # Atomic single-key update writes only snaptrade_last_sync_at.
    synced_at = datetime(2026, 12, 22, 12, 0, tzinfo=UTC).isoformat()
    await AccountRepository(db_session).set_settings_key(account_id, user_id, "snaptrade_last_sync_at", synced_at)
    db_session.expire_all()

    account = await db_session.scalar(select(Account).where(Account.id == account_id))
    assert account is not None and account.settings is not None
    assert account.settings["snaptrade_last_sync_at"] == synced_at
    assert account.settings["scheduled_sync_enabled"] is True
    assert account.settings["scheduled_sync_time"] == "09:15"
    assert account.settings["scheduled_sync_weekdays"] == [1, 3]
    assert account.settings["scheduled_sync_timezone"] == "America/New_York"
    assert account.settings["scheduled_sync_lookback_days"] == 2


async def test_account_response_includes_last_success_and_stale_running_interrupted(
    client: AsyncClient,
    primary_user: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    from datetime import timedelta

    from app.models.broker_import_run import BrokerImportRun
    from app.repositories.broker_import_run_repository import BrokerImportRunRepository

    portfolio_id = await _new_portfolio(client, primary_user["headers"])
    base = f"/api/v1/portfolios/{portfolio_id}/accounts"
    resp = await client.post(
        base,
        json={"name": "Status IBKR", "type": "ibkr"},
        headers=primary_user["headers"],
    )
    assert resp.status_code == 201, resp.text
    account_id = uuid.UUID(resp.json()["data"]["id"])
    user_id = uuid.UUID(primary_user["user_id"])

    await db_session.execute(text(f"SET LOCAL app.current_user_id = '{user_id}'"))  # noqa: S608
    repo = BrokerImportRunRepository(db_session)
    now = datetime.now(UTC)

    ok_run = await repo.create_manual_run(account_id, user_id, now - timedelta(hours=2))
    await repo.mark_success(ok_run.id, user_id, finished_at=now - timedelta(hours=2) + timedelta(seconds=12), trades_created=3, executions_created=5)

    stale_run = BrokerImportRun(
        account_id=account_id,
        user_id=user_id,
        trigger="scheduled",
        slot_date=(now - timedelta(minutes=45)).date(),
        status="running",
        started_at=now - timedelta(minutes=45),
        trades_created=0,
        executions_created=0,
    )
    db_session.add(stale_run)
    await db_session.flush()

    detail = await client.get(f"{base}/{account_id}", headers=primary_user["headers"])
    assert detail.status_code == 200, detail.text
    data = detail.json()["data"]
    assert data["last_sync_success"]["trades_created"] == 3
    assert data["last_sync_success"]["executions_created"] == 5
    assert data["last_sync_error"]["error_message"] == "Interrupted"
    assert data["last_sync_error"]["finished_at"] is None

    listing = await client.get(base, headers=primary_user["headers"])
    assert listing.status_code == 200, listing.text
    matched = [item for item in listing.json()["data"]["items"] if item["id"] == str(account_id)]
    assert len(matched) == 1
    assert matched[0]["last_sync_success"]["trades_created"] == 3
    assert matched[0]["last_sync_error"]["error_message"] == "Interrupted"
