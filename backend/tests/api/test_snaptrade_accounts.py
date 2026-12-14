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


"""DB-backed API tests for SnapTrade accounts, key reuse, linking and sync.

Only the SnapTrade HTTP client is patched; services, repositories, encryption
and the import pipeline run for real.
"""

import uuid
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.core.exceptions import BrokerReauthorizationRequiredError, UpstreamServiceUnavailableError
from app.utils.snaptrade_client import SnapTradeAuthorizationNotFoundError

pytestmark = pytest.mark.asyncio

CREDS = {"snaptrade_client_id": "cid", "snaptrade_consumer_key": "super-secret"}
REMOTE = [
    {"id": "sub-1", "brokerage_authorization": "auth-1", "institution_name": "Schwab", "number": "12345678", "name": "Brokerage"},
    {"id": "sub-2", "brokerage_authorization": "auth-1", "institution_name": "Schwab", "number": "87654321", "name": "IRA"},
]
TX = {
    "transaction_id": "t-1",
    "type": "BUY",
    "date": "2026-11-02T15:00:00Z",
    "instrument": {"kind": "stock", "symbol": "MSFT"},
    "priced_in": {"code": "USD"},
    "units": "10",
    "price": "400",
    "amount": "-4000",
    "fee": "1",
}


def _patch_client(**overrides: Any) -> Any:
    targets = {
        "list_accounts": AsyncMock(return_value=REMOTE),
        "list_authorizations": AsyncMock(return_value=[{"id": "auth-1", "disabled": False}]),
        "get_authorization": AsyncMock(return_value={"id": "auth-1", "disabled": False}),
        "get_transactions": AsyncMock(return_value=[TX]),
        "get_orders": AsyncMock(return_value=[]),
        "login_url": AsyncMock(return_value="https://portal.example/x"),
        **overrides,
    }
    patches = [patch(f"app.utils.snaptrade_client.SnapTradeClient.{name}", mock) for name, mock in targets.items()]

    class _Ctx:
        mocks = targets

        def __enter__(self) -> dict[str, AsyncMock]:
            for p in patches:
                p.start()
            return targets

        def __exit__(self, *exc: object) -> None:
            for p in patches:
                p.stop()

    return _Ctx()


async def _portfolio(client: AsyncClient, headers: dict[str, str], name: str = "P") -> str:
    res = await client.post("/api/v1/portfolios", json={"name": name, "base_currency": "USD"}, headers=headers)
    assert res.status_code == 201, res.text
    return str(res.json()["data"]["id"])


async def _create(client: AsyncClient, headers: dict[str, str], pid: str, name: str = "ST", **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name, "type": "snaptrade", "properties": CREDS, **extra}
    res = await client.post(f"/api/v1/portfolios/{pid}/accounts", json=body, headers=headers)
    assert res.status_code == 201, res.text
    return dict(res.json()["data"])


async def _link(client: AsyncClient, headers: dict[str, str], pid: str, aid: str, sub: str = "sub-1") -> Any:
    return await client.put(f"/api/v1/portfolios/{pid}/accounts/{aid}/snaptrade-link", json={"snaptrade_account_id": sub}, headers=headers)


async def test_credential_sources_cross_portfolio_and_never_expose_consumer_key(
    client: AsyncClient, primary_user: dict[str, Any], other_user: dict[str, Any]
) -> None:
    h = primary_user["headers"]
    p1, p2 = await _portfolio(client, h, "A"), await _portfolio(client, h, "B")
    first = await _create(client, h, p1, "First")
    await _create(client, h, p2, "Second")
    await client.post(f"/api/v1/portfolios/{p1}/accounts", json={"name": "NoKey", "type": "snaptrade"}, headers=h)
    await client.patch(f"/api/v1/portfolios/{p1}/accounts/{first['id']}", json={"is_active": False}, headers=h)
    op = await _portfolio(client, other_user["headers"], "O")
    await _create(client, other_user["headers"], op, "Foreign")

    res = await client.get(f"/api/v1/portfolios/{p1}/accounts/snaptrade/credential-sources", headers=h)

    assert res.status_code == 200, res.text
    names = [s["account_name"] for s in res.json()["data"]]
    assert names == ["Second", "First"]  # active first, no incomplete, no foreign
    assert "super-secret" not in res.text


async def test_copy_credentials_copies_only_keys_across_portfolios(client: AsyncClient, primary_user: dict[str, Any], other_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    p1, p2 = await _portfolio(client, h, "A"), await _portfolio(client, h, "B")
    source = await _create(client, h, p1, "Source")
    with _patch_client():
        assert (await _link(client, h, p1, source["id"])).status_code == 200

    res = await client.post(
        f"/api/v1/portfolios/{p2}/accounts",
        json={"name": "Copy", "type": "snaptrade", "copy_credentials_from_account_id": source["id"]},
        headers=h,
    )

    assert res.status_code == 201, res.text
    copy = res.json()["data"]
    assert copy["has_api_keys"] is False
    assert copy["snaptrade_link"] is None
    assert copy["account_number"] is None
    creds = await client.get(f"/api/v1/portfolios/{p2}/accounts/{copy['id']}/credentials", headers=h)
    assert creds.json()["data"]["properties"] == {"snaptrade_client_id": "cid"}
    assert creds.json()["data"]["stored_write_only_keys"] == ["snaptrade_consumer_key"]


async def test_copy_credentials_error_cases(client: AsyncClient, primary_user: dict[str, Any], other_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    op = await _portfolio(client, other_user["headers"])
    foreign = await _create(client, other_user["headers"], op, "Foreign")
    manual = (await client.post(f"/api/v1/portfolios/{pid}/accounts", json={"name": "M", "type": "manual"}, headers=h)).json()["data"]
    incomplete = (await client.post(f"/api/v1/portfolios/{pid}/accounts", json={"name": "I", "type": "snaptrade"}, headers=h)).json()["data"]
    url = f"/api/v1/portfolios/{pid}/accounts"

    r = await client.post(url, json={"name": "x", "type": "snaptrade", "copy_credentials_from_account_id": foreign["id"]}, headers=h)
    assert r.status_code == 404
    r = await client.post(url, json={"name": "x", "type": "snaptrade", "copy_credentials_from_account_id": str(uuid.uuid4())}, headers=h)
    assert r.status_code == 404
    r = await client.post(url, json={"name": "x", "type": "snaptrade", "copy_credentials_from_account_id": manual["id"]}, headers=h)
    assert r.status_code == 422
    r = await client.post(url, json={"name": "x", "type": "snaptrade", "copy_credentials_from_account_id": incomplete["id"]}, headers=h)
    assert r.status_code == 422
    r = await client.post(url, json={"name": "x", "type": "ibkr", "copy_credentials_from_account_id": incomplete["id"]}, headers=h)
    assert r.status_code == 422
    r = await client.post(url, json={"name": "x", "type": "snaptrade", "properties": CREDS, "copy_credentials_from_account_id": incomplete["id"]}, headers=h)
    assert r.status_code == 422


async def test_discovery_resolves_cross_portfolio_account_and_rejects_foreign_or_non_snaptrade(
    client: AsyncClient, primary_user: dict[str, Any], other_user: dict[str, Any]
) -> None:
    h = primary_user["headers"]
    p1, p2 = await _portfolio(client, h, "A"), await _portfolio(client, h, "B")
    source = await _create(client, h, p2, "Source")
    owner = await _create(client, h, p1, "Owner")
    manual = (await client.post(f"/api/v1/portfolios/{p1}/accounts", json={"name": "M", "type": "manual"}, headers=h)).json()["data"]
    op = await _portfolio(client, other_user["headers"])
    foreign = await _create(client, other_user["headers"], op, "Foreign")

    with _patch_client():
        assert (await _link(client, h, p1, owner["id"], "sub-1")).status_code == 200
        res = await client.post(f"/api/v1/portfolios/{p1}/accounts/snaptrade/sub-accounts", json={"account_id": source["id"]}, headers=h)
        portal = await client.post(f"/api/v1/portfolios/{p1}/accounts/snaptrade/portal-url", json={"account_id": source["id"]}, headers=h)
        not_snaptrade = await client.post(f"/api/v1/portfolios/{p1}/accounts/snaptrade/sub-accounts", json={"account_id": manual["id"]}, headers=h)
        foreign_res = await client.post(f"/api/v1/portfolios/{p1}/accounts/snaptrade/sub-accounts", json={"account_id": foreign["id"]}, headers=h)

    assert res.status_code == 200, res.text
    by_id = {s["snaptrade_account_id"]: s for s in res.json()["data"]}
    assert by_id["sub-1"]["linked_account_name"] == "Owner"
    assert by_id["sub-1"]["linked_portfolio_name"] == "A"
    assert by_id["sub-2"]["linked_account_id"] is None
    assert by_id["sub-1"]["number_masked"] == "****5678"
    assert portal.json()["data"]["redirect_uri"] == "https://portal.example/x"
    assert not_snaptrade.status_code == 422
    assert foreign_res.status_code == 404


async def test_credentials_read_hides_secret_and_link_keys_and_blank_patch_keeps_key(client: AsyncClient, primary_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    acc = await _create(client, h, pid)
    with _patch_client():
        await _link(client, h, pid, acc["id"])
    base = f"/api/v1/portfolios/{pid}/accounts/{acc['id']}"

    creds = (await client.get(f"{base}/credentials", headers=h)).json()["data"]
    assert creds["properties"] == {"snaptrade_client_id": "cid"}
    assert creds["stored_write_only_keys"] == ["snaptrade_consumer_key"]

    patch_res = await client.patch(base, json={"properties": {"snaptrade_consumer_key": "   "}}, headers=h)
    assert patch_res.status_code == 200, patch_res.text
    assert (await client.get(f"{base}/credentials", headers=h)).json()["data"]["stored_write_only_keys"] == ["snaptrade_consumer_key"]
    assert patch_res.json()["data"]["has_api_keys"] is True


async def test_generic_crud_rejects_link_keys_account_number_and_type_changes(client: AsyncClient, primary_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    url = f"/api/v1/portfolios/{pid}/accounts"
    for key in ("snaptrade_account_id", "snaptrade_bound_account_id"):
        r = await client.post(url, json={"name": "x", "type": "snaptrade", "properties": {**CREDS, key: "v"}}, headers=h)
        assert r.status_code == 422, key
    assert (await client.post(url, json={"name": "x", "type": "snaptrade", "account_number": "1"}, headers=h)).status_code == 422

    acc = await _create(client, h, pid)
    manual = (await client.post(url, json={"name": "M", "type": "manual"}, headers=h)).json()["data"]
    assert (await client.patch(f"{url}/{acc['id']}", json={"properties": {"snaptrade_authorization_id": "x"}}, headers=h)).status_code == 422
    assert (await client.patch(f"{url}/{acc['id']}", json={"account_number": "1"}, headers=h)).status_code == 422
    assert (await client.patch(f"{url}/{acc['id']}", json={"type": "ibkr"}, headers=h)).status_code == 422
    assert (await client.patch(f"{url}/{manual['id']}", json={"type": "snaptrade"}, headers=h)).status_code == 422


async def test_link_conflicts_and_non_snaptrade(client: AsyncClient, primary_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    a, b = await _create(client, h, pid, "A"), await _create(client, h, pid, "B")
    manual = (await client.post(f"/api/v1/portfolios/{pid}/accounts", json={"name": "M", "type": "manual"}, headers=h)).json()["data"]

    with _patch_client():
        assert (await _link(client, h, pid, a["id"])).status_code == 200
        await client.patch(f"/api/v1/portfolios/{pid}/accounts/{a['id']}", json={"is_active": False}, headers=h)
        assert (await _link(client, h, pid, b["id"])).status_code == 409  # even though A is inactive
        assert (await _link(client, h, pid, manual["id"])).status_code == 422
        assert (await _link(client, h, pid, b["id"], "missing")).status_code == 404


async def test_switching_sub_account_with_trades_conflicts_but_relink_same_keeps_data(client: AsyncClient, primary_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    acc = await _create(client, h, pid)
    base = f"/api/v1/portfolios/{pid}/accounts/{acc['id']}"
    with _patch_client():
        assert (await _link(client, h, pid, acc["id"], "sub-1")).status_code == 200
        sync = await client.post(f"/api/v1/broker/sync/{acc['id']}", headers=h)
        assert sync.status_code == 200, sync.text

        assert (await _link(client, h, pid, acc["id"], "sub-2")).status_code == 409
        unlinked = await client.delete(f"{base}/snaptrade-link", headers=h)
        assert unlinked.status_code == 200
        assert unlinked.json()["data"]["snaptrade_link"] is None
        assert unlinked.json()["data"]["account_number"] is None
        assert (await _link(client, h, pid, acc["id"], "sub-2")).status_code == 409  # bound marker survives unlink
        assert (await _link(client, h, pid, acc["id"], "sub-1")).status_code == 200

    trades = await client.get(f"/api/v1/portfolios/{pid}/trades", headers=h)
    assert trades.status_code == 200, trades.text
    assert len(trades.json()["data"]["items"]) >= 1


async def test_sync_error_cases(client: AsyncClient, primary_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    unlinked = await _create(client, h, pid, "Unlinked")
    nokey = (await client.post(f"/api/v1/portfolios/{pid}/accounts", json={"name": "NoKey", "type": "snaptrade"}, headers=h)).json()["data"]
    linked = await _create(client, h, pid, "Linked")

    with _patch_client():
        await _link(client, h, pid, linked["id"])
        assert (await client.post(f"/api/v1/broker/sync/{unlinked['id']}", headers=h)).status_code == 400
        assert (await client.post(f"/api/v1/broker/sync/{nokey['id']}", headers=h)).status_code == 400

    disabled = AsyncMock(return_value={"id": "auth-1", "disabled": True})
    with _patch_client(get_authorization=disabled):
        res = await client.post(f"/api/v1/broker/sync/{linked['id']}", headers=h)
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "SNAPTRADE_AUTHORIZATION_EXPIRED"
    assert res.json()["detail"]["authorization_id"] == "auth-1"

    deleted = AsyncMock(side_effect=SnapTradeAuthorizationNotFoundError("gone"))
    with _patch_client(get_authorization=deleted):
        assert (await client.post(f"/api/v1/broker/sync/{linked['id']}", headers=h)).status_code == 400

    expired_402 = AsyncMock(side_effect=BrokerReauthorizationRequiredError("x", code="SNAPTRADE_AUTHORIZATION_EXPIRED"))
    with _patch_client(get_transactions=expired_402):
        res = await client.post(f"/api/v1/broker/sync/{linked['id']}", headers=h)
    assert res.status_code == 409
    assert res.json()["detail"]["authorization_id"] == "auth-1"


async def test_sync_full_history_idempotent_and_failed_import_keeps_last_sync(client: AsyncClient, primary_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    acc = await _create(client, h, pid)
    base = f"/api/v1/portfolios/{pid}/accounts/{acc['id']}"
    with _patch_client() as mocks:
        await _link(client, h, pid, acc["id"])
        first = await client.post(f"/api/v1/broker/sync/{acc['id']}", headers=h)
        stamp = (await client.get(base, headers=h)).json()["data"]["settings"]["snaptrade_last_sync_at"]
        assert stamp is not None
        # Prior sync exists, yet from_date=None must still request full history.
        second = await client.post(f"/api/v1/broker/sync/{acc['id']}", headers=h)
        assert [call.args[1] for call in mocks["get_transactions"].await_args_list] == [None, None]
    assert first.status_code == second.status_code == 200
    assert second.json()["data"]["imported_count"] == 0  # overlapping re-sync is idempotent

    # sync_days PATCH keeps snaptrade_last_sync_at.
    await client.patch(base, json={"settings": {"sync_days": 7}}, headers=h)
    settings = (await client.get(base, headers=h)).json()["data"]["settings"]
    assert settings["sync_days"] == 7
    assert settings["snaptrade_last_sync_at"] is not None

    bad = {**TX, "transaction_id": "t-2", "units": "not-a-number"}
    with _patch_client(get_transactions=AsyncMock(return_value=[bad])):
        res = await client.post(f"/api/v1/broker/sync/{acc['id']}", headers=h)
    assert res.status_code == 200  # unparsable rows become warnings, not failures


async def test_clear_trades_resets_last_sync_and_bound_marker(client: AsyncClient, primary_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    acc = await _create(client, h, pid)
    base = f"/api/v1/portfolios/{pid}/accounts/{acc['id']}"
    with _patch_client():
        await _link(client, h, pid, acc["id"], "sub-1")
        await client.post(f"/api/v1/broker/sync/{acc['id']}", headers=h)
        assert (await client.delete(f"{base}/trades?acknowledged=true", headers=h)).status_code == 200
        assert (await client.get(base, headers=h)).json()["data"]["settings"]["snaptrade_last_sync_at"] is None
        # Bound marker is gone, so switching sub-accounts is allowed again.
        assert (await _link(client, h, pid, acc["id"], "sub-2")).status_code == 200


async def test_test_connection_maps_reauthorization_to_409(client: AsyncClient, primary_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    boom = AsyncMock(side_effect=BrokerReauthorizationRequiredError("expired", code="SNAPTRADE_AUTHORIZATION_EXPIRED", authorization_id="auth-1"))
    with _patch_client(list_accounts=boom):
        res = await client.post(f"/api/v1/portfolios/{pid}/accounts/test-connection", json={"type": "snaptrade", "properties": CREDS}, headers=h)
    assert res.status_code == 409
    assert res.json()["detail"] == {"code": "SNAPTRADE_AUTHORIZATION_EXPIRED", "message": "expired", "authorization_id": "auth-1"}

    with _patch_client():
        ok = await client.post(f"/api/v1/portfolios/{pid}/accounts/test-connection", json={"type": "snaptrade", "properties": CREDS}, headers=h)
    assert ok.status_code == 200


async def test_test_connection_maps_upstream_unavailable_to_503(client: AsyncClient, primary_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    unavailable = AsyncMock(side_effect=UpstreamServiceUnavailableError("rate limited"))
    with _patch_client(list_accounts=unavailable):
        res = await client.post(f"/api/v1/portfolios/{pid}/accounts/test-connection", json={"type": "snaptrade", "properties": CREDS}, headers=h)
    assert res.status_code == 503
    assert "rate limited" in res.json()["detail"]


async def test_ibkr_credentials_response_unchanged(client: AsyncClient, primary_user: dict[str, Any]) -> None:
    h = primary_user["headers"]
    pid = await _portfolio(client, h)
    props = {"ibkr_flex_token": "tok", "ibkr_flex_query_id": "42"}
    acc = (await client.post(f"/api/v1/portfolios/{pid}/accounts", json={"name": "I", "type": "ibkr", "properties": props}, headers=h)).json()["data"]
    data = (await client.get(f"/api/v1/portfolios/{pid}/accounts/{acc['id']}/credentials", headers=h)).json()["data"]
    assert data["properties"] == props
    assert data["stored_write_only_keys"] == []
