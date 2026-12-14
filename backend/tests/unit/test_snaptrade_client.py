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


"""Unit tests for the SnapTrade HTTP client (mocked transport)."""

import base64
import hashlib
import hmac
import json
from datetime import date

import httpx
import pytest

from app.core.exceptions import BrokerReauthorizationRequiredError, ConfigurationError, UpstreamServiceUnavailableError
from app.utils import snaptrade_client
from app.utils.snaptrade_client import SnapTradeAuthorizationNotFoundError, SnapTradeClient, build_signature

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_limiter() -> None:
    snaptrade_client._CALL_LOG.clear()
    snaptrade_client._CALL_LOCKS.clear()


def _client(handler: httpx.MockTransport, sleeps: list[float] | None = None) -> SnapTradeClient:
    async def fake_sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)

    return SnapTradeClient("CID", "secret", transport=handler, sleep=fake_sleep)


def test_signature_matches_canonical_string() -> None:
    expected_string = '{"content":null,"path":"/accounts/all","query":"clientId=CID&timestamp=1700000000"}'
    expected = base64.b64encode(hmac.new(b"secret", expected_string.encode(), hashlib.sha256).digest()).decode()
    assert build_signature("secret", path="/accounts/all", query="clientId=CID&timestamp=1700000000", content=None) == expected


def test_signature_sorts_body_keys() -> None:
    a = build_signature("k", path="/p", query="q", content={"b": 1, "a": 2})
    b = build_signature("k", path="/p", query="q", content={"a": 2, "b": 1})
    assert a == b


async def test_requests_are_signed_and_carry_client_id() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/authorizations":
            return httpx.Response(200, json=[{"id": "c1", "brokerage": {"name": "Schwab"}}])
        return httpx.Response(
            200,
            json={"results": [{"kind": "investment", "id": "a1", "connection_id": "c1", "display_name": "Individual", "masked_account_number": "****130"}]},
        )

    accounts = await _client(httpx.MockTransport(handler)).list_accounts()

    assert accounts == [{"id": "a1", "brokerage_authorization": "c1", "institution_name": "Schwab", "name": "Individual", "number": "****130"}]
    request = seen[0]
    assert request.url.params["clientId"] == "CID"
    assert "timestamp" in request.url.params
    expected = build_signature("secret", path=request.url.path, query=request.url.query.decode(), content=None)
    assert request.headers["Signature"] == expected


async def test_get_transactions_merges_pages() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        page = [{"transaction_id": str(i)} for i in range(offset, min(offset + 1000, 1500))]
        return httpx.Response(200, json={"data": page, "pagination": {"offset": offset, "limit": 1000, "total": 1500}})

    result = await _client(httpx.MockTransport(handler)).get_transactions("acc", date(2026, 1, 1), date(2026, 12, 14))

    assert len(result) == 1500


async def test_429_then_success_uses_reset_header() -> None:
    calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"X-RateLimit-Account-Reset": "3"})
        return httpx.Response(200, json={"data": [], "pagination": {"total": 0}})

    result = await _client(httpx.MockTransport(handler), sleeps).get_transactions("acc", None, None)

    assert result == []
    assert sleeps == [3.0]


async def test_persistent_429_raises_upstream_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    with pytest.raises(UpstreamServiceUnavailableError):
        await _client(httpx.MockTransport(handler), []).list_accounts()


async def test_disabled_connection_402_requires_reauthorization() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"code": "3003"})

    with pytest.raises(BrokerReauthorizationRequiredError) as exc_info:
        await _client(httpx.MockTransport(handler)).list_accounts()
    assert exc_info.value.code == "SNAPTRADE_AUTHORIZATION_EXPIRED"


async def test_deleted_authorization_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    with pytest.raises(SnapTradeAuthorizationNotFoundError):
        await _client(httpx.MockTransport(handler)).get_authorization("auth-1")


async def test_unauthorized_maps_to_configuration_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    with pytest.raises(ConfigurationError):
        await _client(httpx.MockTransport(handler)).list_accounts()


async def test_login_url_sends_reconnect_in_body() -> None:
    bodies: list[object] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"redirectURI": "https://portal.example/x"})

    url = await _client(httpx.MockTransport(handler)).login_url(reconnect="auth-1")

    assert url == "https://portal.example/x"
    assert bodies == [{"connectionType": "read", "reconnect": "auth-1"}]


async def test_get_orders_returns_v2_orders_list() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"orders": [{"status": "EXECUTED", "time_executed": "2026-12-01T15:00:00Z"}]})

    orders = await _client(httpx.MockTransport(handler)).get_orders("acc")

    assert orders == [{"status": "EXECUTED", "time_executed": "2026-12-01T15:00:00Z"}]
    assert seen[0].url.path == "/accounts/acc/orders/v2"
    assert seen[0].url.params["days"] == "90"


async def test_get_orders_missing_orders_key_raises_upstream_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": []})

    with pytest.raises(UpstreamServiceUnavailableError):
        await _client(httpx.MockTransport(handler)).get_orders("acc")
