"""API tests for the Schwab remote token source: guarded OAuth routes, status and sync."""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import AsyncClient

from app.services.brokers.schwab import token_service

_TS_URL = "https://tokens.example.com"
_TS_KEY = "fake-service-key"
_REMOTE_PROPS = {
    "schwab_token_source": "remote",
    "schwab_token_service_url": _TS_URL,
    "schwab_token_service_api_key": _TS_KEY,
}


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _iso(seconds: float) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


async def _register(client: AsyncClient, username: str) -> str:
    password = "S3cureP@ss99"
    reg = await client.post("/api/v1/auth/register", json={"username": username, "email": f"{username}@example.com", "password": password})
    assert reg.status_code == 201, reg.text
    login = await client.post("/api/v1/auth/token", data={"username": username, "password": password})
    assert login.status_code == 200, login.text
    return str(login.json()["access_token"])


async def _create_account(client: AsyncClient, token: str, properties: dict[str, str] | None, *, portfolio_name: str = "P") -> tuple[str, str]:
    portfolio = await client.post("/api/v1/portfolios", json={"name": portfolio_name, "base_currency": "USD"}, headers=_auth(token))
    assert portfolio.status_code == 201, portfolio.text
    portfolio_id = str(portfolio.json()["data"]["id"])
    account = await client.post(
        f"/api/v1/portfolios/{portfolio_id}/accounts",
        json={"name": "Schwab", "type": "schwab", "properties": properties},
        headers=_auth(token),
    )
    assert account.status_code == 201, account.text
    return portfolio_id, str(account.json()["data"]["id"])


@pytest.fixture
def token_svc(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[Callable[[httpx.Request], httpx.Response]], list[httpx.Request]]]:
    token_service.clear_token_cache()

    def install(responder: Callable[[httpx.Request], httpx.Response]) -> list[httpx.Request]:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return responder(request)

        monkeypatch.setattr(token_service, "TOKEN_SERVICE_TRANSPORT", httpx.MockTransport(handler))
        return seen

    yield install
    token_service.clear_token_cache()


@pytest.mark.integration
class TestGuardedOAuthRoutes:
    """authorize, complete, disconnect and callback for remote and foreign accounts."""

    async def test_remote_account_is_refused_with_409(self, client: AsyncClient) -> None:
        token = await _register(client, "rts_owner")
        _, account_id = await _create_account(client, token, _REMOTE_PROPS)

        authorize = await client.post(f"/api/v1/broker/schwab/authorize/{account_id}", headers=_auth(token))
        complete = await client.post(
            f"/api/v1/broker/schwab/complete/{account_id}", json={"redirect_url": "https://127.0.0.1/?code=c&state=s"}, headers=_auth(token)
        )
        disconnect = await client.delete(f"/api/v1/broker/schwab/connect/{account_id}", headers=_auth(token))

        for response in (authorize, complete, disconnect):
            assert response.status_code == 409, response.text
            detail = response.json()["detail"]
            assert detail["code"] == "SCHWAB_TOKEN_SOURCE_REMOTE"
            assert detail["message"]

    async def test_other_users_remote_account_is_404(self, client: AsyncClient) -> None:
        owner = await _register(client, "rts_owner2")
        _, account_id = await _create_account(client, owner, _REMOTE_PROPS)
        other = await _register(client, "rts_other2")

        authorize = await client.post(f"/api/v1/broker/schwab/authorize/{account_id}", headers=_auth(other))
        complete = await client.post(
            f"/api/v1/broker/schwab/complete/{account_id}", json={"redirect_url": "https://127.0.0.1/?code=c&state=s"}, headers=_auth(other)
        )
        disconnect = await client.delete(f"/api/v1/broker/schwab/connect/{account_id}", headers=_auth(other))
        status = await client.get(f"/api/v1/broker/schwab/status/{account_id}", headers=_auth(other))

        assert [r.status_code for r in (authorize, complete, disconnect, status)] == [404, 404, 404, 404]

    async def test_local_account_keeps_working(self, client: AsyncClient) -> None:
        token = await _register(client, "rts_local")
        _, account_id = await _create_account(client, token, {"schwab_app_key": "k", "schwab_app_secret": "s"})
        response = await client.delete(f"/api/v1/broker/schwab/connect/{account_id}", headers=_auth(token))
        assert response.status_code == 200, response.text
        assert response.json()["data"]["token_source"] == "local"

    async def test_callback_for_remote_account_answers_409_html(self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.services.brokers.schwab.oauth import SchwabOAuth

        token = await _register(client, "rts_cb")
        await _create_account(client, token, _REMOTE_PROPS)
        monkeypatch.setattr("app.services.brokers.schwab.oauth.settings.schwab_oauth_mode", "callback")

        async def fake_resolve(self: SchwabOAuth, state: str) -> object:
            del state
            return (await self._account_repo.list_accounts_with_property_key_unscoped("schwab_token_source"))[0]

        monkeypatch.setattr(SchwabOAuth, "_resolve_account_by_oauth_state", fake_resolve)
        with patch.object(SchwabOAuth, "_exchange_and_store", new=AsyncMock()) as exchange:
            response = await client.get("/api/v1/broker/schwab/callback", params={"code": "c", "state": "s"})

        assert response.status_code == 409, response.text
        assert "token service" in response.text
        exchange.assert_not_awaited()


@pytest.mark.integration
class TestStatusRoute:
    """GET /broker/schwab/status/{account_id} for local and remote accounts."""

    async def test_local_status(self, client: AsyncClient, token_svc: Callable[..., list[httpx.Request]]) -> None:
        seen = token_svc(lambda _r: pytest.fail("no token-service call expected"))
        token = await _register(client, "rts_st_local")
        _, account_id = await _create_account(client, token, {"schwab_app_key": "k", "schwab_app_secret": "s"})
        response = await client.get(f"/api/v1/broker/schwab/status/{account_id}", headers=_auth(token))
        data = response.json()["data"]
        assert response.status_code == 200
        assert data["token_source"] == "local"
        assert data["token_service_state"] is None
        assert data["days_remaining"] is None
        assert data["refresh_token_expires_at"] is None
        assert data["connected"] is False
        assert seen == []

    async def test_remote_connected_and_no_secrets_in_response(self, client: AsyncClient, token_svc: Callable[..., list[httpx.Request]]) -> None:
        body = {"state": "connected", "expires_at": _iso(900), "refresh_token_expires_at": _iso(3 * 86400 + 5 * 3600), "last_refresh_at": None}
        token_svc(lambda _r: httpx.Response(200, json=body))
        token = await _register(client, "rts_st_remote")
        _, account_id = await _create_account(client, token, _REMOTE_PROPS)
        response = await client.get(f"/api/v1/broker/schwab/status/{account_id}", headers=_auth(token))
        data = response.json()["data"]
        assert response.status_code == 200
        assert (data["connected"], data["token_source"], data["token_service_state"], data["days_remaining"]) == (True, "remote", "connected", 3)
        assert _TS_KEY not in response.text
        assert _TS_URL not in response.text

    async def test_remote_status_with_full_client_url(self, client: AsyncClient, token_svc: Callable[..., list[httpx.Request]]) -> None:
        body = {"state": "connected", "expires_at": _iso(900), "refresh_token_expires_at": _iso(86400), "last_refresh_at": None}
        seen = token_svc(lambda _r: httpx.Response(200, json=body))
        token = await _register(client, "rts_st_full_url")
        _, account_id = await _create_account(client, token, {**_REMOTE_PROPS, "schwab_token_service_url": f"{_TS_URL}/v1/schwab/apps/my-app/"})
        response = await client.get(f"/api/v1/broker/schwab/status/{account_id}", headers=_auth(token))
        assert response.status_code == 200, response.text
        assert response.json()["data"]["token_service_state"] == "connected"
        assert [str(r.url) for r in seen] == [f"{_TS_URL}/v1/schwab/apps/my-app/status"]

    async def test_create_rejects_endpoint_url(self, client: AsyncClient) -> None:
        token = await _register(client, "rts_endpoint_url")
        portfolio = await client.post("/api/v1/portfolios", json={"name": "P", "base_currency": "USD"}, headers=_auth(token))
        response = await client.post(
            f"/api/v1/portfolios/{portfolio.json()['data']['id']}/accounts",
            json={
                "name": "Schwab",
                "type": "schwab",
                "properties": {**_REMOTE_PROPS, "schwab_token_service_url": f"{_TS_URL}/v1/schwab/apps/my-app/access-token"},
            },
            headers=_auth(token),
        )
        assert response.status_code == 422, response.text
        assert "/v1/schwab/apps/<app_id>" in response.text

    async def test_remote_status_answers_200_when_token_service_is_down(self, client: AsyncClient, token_svc: Callable[..., list[httpx.Request]]) -> None:
        def down(_r: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        token_svc(down)
        token = await _register(client, "rts_st_down")
        _, account_id = await _create_account(client, token, _REMOTE_PROPS)
        response = await client.get(f"/api/v1/broker/schwab/status/{account_id}", headers=_auth(token))
        data = response.json()["data"]
        assert response.status_code == 200
        assert (data["connected"], data["token_service_state"]) == (False, "unreachable")

    async def test_remote_status_rejected_key(self, client: AsyncClient, token_svc: Callable[..., list[httpx.Request]]) -> None:
        token_svc(lambda _r: httpx.Response(401, json={"code": "INVALID_SERVICE_KEY"}))
        token = await _register(client, "rts_st_rej")
        _, account_id = await _create_account(client, token, _REMOTE_PROPS)
        response = await client.get(f"/api/v1/broker/schwab/status/{account_id}", headers=_auth(token))
        assert response.status_code == 200
        assert response.json()["data"]["token_service_state"] == "rejected"


@pytest.mark.integration
class TestSyncAndTestConnectionRoutes:
    """REAUTH_REQUIRED surfaces as 409 on sync and test-connection."""

    async def test_sync_reauth_required_is_409_with_code(self, client: AsyncClient, token_svc: Callable[..., list[httpx.Request]]) -> None:
        token_svc(lambda _r: httpx.Response(503, json={"code": "REAUTH_REQUIRED"}))
        token = await _register(client, "rts_sync")
        _, account_id = await _create_account(client, token, _REMOTE_PROPS)
        response = await client.post(f"/api/v1/broker/sync/{account_id}", headers=_auth(token))
        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED"
        assert "token service" in detail["message"].lower()

    async def test_test_connection_reauth_required_is_409(self, client: AsyncClient, token_svc: Callable[..., list[httpx.Request]]) -> None:
        token_svc(lambda _r: httpx.Response(503, json={"code": "REAUTH_REQUIRED"}))
        token = await _register(client, "rts_tc")
        portfolio_id, account_id = await _create_account(client, token, _REMOTE_PROPS)
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/accounts/test-connection",
            json={"type": "schwab", "account_id": account_id, "properties": {}},
            headers=_auth(token),
        )
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED"

    async def test_test_connection_schwab_401_is_400_with_details_and_no_forced_refresh(
        self, client: AsyncClient, token_svc: Callable[..., list[httpx.Request]]
    ) -> None:
        seen = token_svc(lambda _r: httpx.Response(200, json={"access_token": "ts-a", "token_type": "Bearer", "expires_at": _iso(1800)}))
        token = await _register(client, "rts_tc_rej")
        portfolio_id, account_id = await _create_account(client, token, _REMOTE_PROPS)
        request = httpx.Request("GET", "https://api.schwabapi.test/accounts")
        rejected = httpx.HTTPStatusError("401", request=request, response=httpx.Response(401, request=request))
        with patch("app.services.brokers.schwab.adapter.SchwabClient.get_account_numbers", new=AsyncMock(side_effect=rejected)) as numbers:
            response = await client.post(
                f"/api/v1/portfolios/{portfolio_id}/accounts/test-connection",
                json={"type": "schwab", "account_id": account_id, "properties": {}},
                headers=_auth(token),
            )
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "SCHWAB_REQUEST_REJECTED"
        assert (detail["status_code"], detail["app_id"], detail["source"]) == (401, "default", "remote")
        assert "Schwab rejected the request (HTTP 401)" in detail["message"]
        assert numbers.await_count == 1
        assert [r.method for r in seen] == ["GET"]

    async def test_test_connection_with_disallowed_url_is_400_without_request(self, client: AsyncClient, token_svc: Callable[..., list[httpx.Request]]) -> None:
        seen = token_svc(lambda _r: pytest.fail("no request expected"))
        token = await _register(client, "rts_tc_url")
        portfolio_id, _ = await _create_account(client, token, None)
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/accounts/test-connection",
            json={"type": "schwab", "properties": {**_REMOTE_PROPS, "schwab_token_service_url": "http://tokens.example.com"}},
            headers=_auth(token),
        )
        assert response.status_code in (400, 422), response.text
        assert seen == []


@pytest.mark.integration
class TestApiKeyNotEchoedInValidationErrors:
    """A 422 on account create/update must not return the submitted token-service API key."""

    async def test_create_422_redacts_api_key(self, client: AsyncClient) -> None:
        token = await _register(client, "rts_red_c")
        portfolio = await client.post("/api/v1/portfolios", json={"name": "P", "base_currency": "USD"}, headers=_auth(token))
        portfolio_id = portfolio.json()["data"]["id"]
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/accounts",
            json={"name": "Schwab", "type": "schwab", "properties": {**_REMOTE_PROPS, "schwab_token_source": "hybrid", "schwab_app_key": "keep-visible"}},
            headers=_auth(token),
        )
        assert response.status_code == 422
        assert _TS_KEY not in response.text
        assert "[REDACTED]" in response.text
        assert response.json()["detail"][0]["loc"][0] == "body"

    async def test_update_422_redacts_api_key(self, client: AsyncClient) -> None:
        token = await _register(client, "rts_red_u")
        portfolio_id, account_id = await _create_account(client, token, None)
        response = await client.patch(
            f"/api/v1/portfolios/{portfolio_id}/accounts/{account_id}",
            json={"properties": {"schwab_token_service_api_key": _TS_KEY, "schwab_token_service_url": "http://tokens.example.com"}},
            headers=_auth(token),
        )
        assert response.status_code == 422
        assert _TS_KEY not in response.text
        assert "[REDACTED]" in response.text

    async def test_redaction_is_case_insensitive(self, client: AsyncClient) -> None:
        token = await _register(client, "rts_red_case")
        portfolio_id, account_id = await _create_account(client, token, None)
        response = await client.patch(
            f"/api/v1/portfolios/{portfolio_id}/accounts/{account_id}",
            json={"properties": {"SCHWAB_TOKEN_SERVICE_API_KEY": _TS_KEY, "Schwab_Token_Service_Api_Key": _TS_KEY + "2"}},
            headers=_auth(token),
        )
        assert response.status_code == 422
        assert _TS_KEY not in response.text
        assert "[REDACTED]" in response.text

    async def test_other_credential_secrets_are_redacted_too(self, client: AsyncClient) -> None:
        token = await _register(client, "rts_red_all")
        portfolio = await client.post("/api/v1/portfolios", json={"name": "P", "base_currency": "USD"}, headers=_auth(token))
        response = await client.post(
            f"/api/v1/portfolios/{portfolio.json()['data']['id']}/accounts",
            json={
                "name": "Schwab",
                "type": "schwab",
                "properties": {
                    "schwab_app_secret": "app-secret-value",
                    "ibkr_flex_token": "flex-value",
                    "snaptrade_account_id": "x",
                    "schwab_app_key": "keep-visible",
                },
            },
            headers=_auth(token),
        )
        assert response.status_code == 422
        assert "app-secret-value" not in response.text
        assert "flex-value" not in response.text
        assert "keep-visible" in response.text

    async def test_other_validation_errors_are_unchanged(self, client: AsyncClient) -> None:
        token = await _register(client, "rts_red_o")
        response = await client.post("/api/v1/portfolios", json={"name": ""}, headers=_auth(token))
        assert response.status_code == 422
        assert response.json()["detail"][0]["type"]


@pytest.mark.integration
class TestEmptyUrlAndRetryAfter:
    async def test_empty_url_and_key_are_accepted_for_local_accounts(self, client: AsyncClient) -> None:
        token = await _register(client, "rts_empty_local")
        _, account_id = await _create_account(
            client, token, {"schwab_token_source": "local", "schwab_token_service_url": "", "schwab_token_service_api_key": ""}
        )
        assert account_id

    async def test_empty_url_is_rejected_by_the_service_for_remote(self, client: AsyncClient) -> None:
        token = await _register(client, "rts_empty_remote")
        portfolio = await client.post("/api/v1/portfolios", json={"name": "P", "base_currency": "USD"}, headers=_auth(token))
        response = await client.post(
            f"/api/v1/portfolios/{portfolio.json()['data']['id']}/accounts",
            json={"name": "S", "type": "schwab", "properties": {**_REMOTE_PROPS, "schwab_token_service_url": ""}},
            headers=_auth(token),
        )
        assert response.status_code == 422
        assert "schwab_token_service_url" in response.text

    async def test_sync_503_carries_retry_after_from_rate_limit(self, client: AsyncClient, token_svc: Callable[..., list[httpx.Request]]) -> None:
        def respond(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                return httpx.Response(429, json={"code": "REFRESH_RATE_LIMITED"}, headers={"Retry-After": "7"})
            return httpx.Response(200, json={"access_token": "t", "expires_at": _iso(1800), "refresh_token_expires_at": _iso(86400), "app_key": "k"})

        token_svc(respond)
        request = httpx.Request("GET", "https://api.schwabapi.test/accounts")
        unauthorized = httpx.HTTPStatusError("401", request=request, response=httpx.Response(401, request=request))
        token = await _register(client, "rts_retry")
        _, account_id = await _create_account(client, token, _REMOTE_PROPS)
        with patch("app.services.brokers.schwab.adapter.SchwabClient.get_account_numbers", new=AsyncMock(side_effect=unauthorized)):
            response = await client.post(f"/api/v1/broker/sync/{account_id}", headers=_auth(token))
        assert response.status_code == 503, response.text
        assert response.headers["Retry-After"] == "7"
