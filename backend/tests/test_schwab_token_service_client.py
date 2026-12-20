"""Unit tests for the Schwab token-service client, error mapping and token cache."""

import asyncio
import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import httpx
import pytest

from app.core.exceptions import BrokerReauthorizationRequiredError, ConfigurationError, UpstreamServiceUnavailableError
from app.services.brokers.schwab import token_service
from app.services.brokers.schwab.token_service import (
    AppNotAllowed,
    InvalidServiceKey,
    InvalidTokenServiceResponse,
    ReauthRequired,
    RefreshRateLimited,
    RequestRejected,
    SchwabTokenServiceClient,
    ServiceKeyDisabled,
    TokenServiceError,
    TokenServiceUnavailable,
    UnexpectedAnswer,
    force_refresh_access_token,
    get_access_token,
    get_service_status,
    redact_headers,
)

URL = "https://tokens.example.com"
API_KEY = "fake-service-key-1"
ACCESS = "fake-access-token-1"


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _token_body(*, seconds: float = 1800, access: str = ACCESS) -> dict[str, str]:
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_at": _iso(datetime.now(UTC) + timedelta(seconds=seconds)),
        "refresh_token_expires_at": _iso(datetime.now(UTC) + timedelta(days=3, hours=5)),
        "app_key": "fake-app-key",
    }


def _problem(status: int, code: str, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, json={"title": "x", "status": status, "code": code, "detail": "leaky-detail"}, headers=headers)


class Recorder:
    """MockTransport handler that records requests and delegates to a responder."""

    def __init__(self, responder: Callable[[httpx.Request], httpx.Response]) -> None:
        self.responder = responder
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.responder(request)


@pytest.fixture(autouse=True)
def _isolated_cache(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    token_service.clear_token_cache()
    yield
    token_service.clear_token_cache()


def _install(monkeypatch: pytest.MonkeyPatch, responder: Callable[[httpx.Request], httpx.Response]) -> Recorder:
    recorder = Recorder(responder)
    monkeypatch.setattr(token_service, "TOKEN_SERVICE_TRANSPORT", httpx.MockTransport(recorder))
    return recorder


async def _client_call(monkeypatch: pytest.MonkeyPatch, response: httpx.Response) -> None:
    _install(monkeypatch, lambda _r: response)
    async with SchwabTokenServiceClient(URL, API_KEY) as client:
        await client.fetch_access_token()


# ---- client: success ----------------------------------------------------------------


async def test_fetch_access_token_sends_contract_request(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body()))
    async with SchwabTokenServiceClient(URL + "/", API_KEY) as client:
        token = await client.fetch_access_token()
    request = recorder.requests[0]
    assert request.method == "GET"
    assert str(request.url) == f"{URL}/v1/schwab/apps/default/access-token"
    assert request.headers["Authorization"] == f"Bearer {API_KEY}"
    assert token.access_token == ACCESS
    assert token.app_key == "fake-app-key"
    assert token.refresh_token_expires_at is not None
    assert token.seconds_remaining() > 1700


async def test_app_id_comes_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_service.settings, "schwab_token_service_app_id", "other-app")
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body()))
    async with SchwabTokenServiceClient(URL, API_KEY) as client:
        await client.fetch_access_token()
    assert str(recorder.requests[0].url).endswith("/v1/schwab/apps/other-app/access-token")


async def test_full_client_url_supplies_app_id_without_doubled_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_service.settings, "schwab_token_service_app_id", "setting-app")
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body()))
    async with SchwabTokenServiceClient(f"{URL}/base/v1/schwab/apps/url-app/", API_KEY) as client:
        assert client.app_id == "url-app"
        await client.fetch_access_token()
        await client.force_refresh("2026-12-21T10:30:00Z")
    assert [str(r.url) for r in recorder.requests] == [
        f"{URL}/base/v1/schwab/apps/url-app/access-token",
        f"{URL}/base/v1/schwab/apps/url-app/access-token/refresh",
    ]


async def test_app_not_allowed_names_app_id_from_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, lambda _r: _problem(403, "APP_NOT_ALLOWED"))
    with pytest.raises(ConfigurationError, match="'url-app'"):
        await get_access_token(f"{URL}/v1/schwab/apps/url-app", API_KEY)


def test_cache_key_uses_base_url_and_effective_app_id() -> None:
    assert token_service.cache_key(f"{URL}/v1/schwab/apps/default", API_KEY) == token_service.cache_key(URL, API_KEY)
    assert token_service.cache_key(f"{URL}/v1/schwab/apps/other", API_KEY)[:2] == (URL, "other")


async def test_invalid_service_path_is_a_configuration_error(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body()))
    with pytest.raises(ConfigurationError, match="schwab_token_service_url"):
        await get_access_token(f"{URL}/v1/schwab/apps/default/access-token", API_KEY)
    assert recorder.requests == []


async def test_force_refresh_sends_rejected_expires_at_verbatim(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body()))
    async with SchwabTokenServiceClient(URL, API_KEY) as client:
        await client.force_refresh("2026-12-21T10:30:00Z")
    request = recorder.requests[0]
    assert request.method == "POST"
    assert str(request.url) == f"{URL}/v1/schwab/apps/default/access-token/refresh"
    assert json.loads(request.content) == {"rejected_expires_at": "2026-12-21T10:30:00Z"}


async def test_force_refresh_uses_expires_at_of_rejected_token(monkeypatch: pytest.MonkeyPatch) -> None:
    body = _token_body()
    body["expires_at"] = "2026-12-21T10:30:00Z"
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=body))
    async with SchwabTokenServiceClient(URL, API_KEY) as client:
        rejected = await client.fetch_access_token()
        await client.force_refresh(rejected)
    assert json.loads(recorder.requests[1].content) == {"rejected_expires_at": "2026-12-21T10:30:00Z"}


async def test_status_parses_state_and_times(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {"state": "connected", "expires_at": "2026-12-21T10:30:00Z", "refresh_token_expires_at": "2026-12-27T09:00:00Z", "last_refresh_at": None}
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=body))
    status = await get_service_status(URL, API_KEY)
    assert str(recorder.requests[0].url) == f"{URL}/v1/schwab/apps/default/status"
    assert status.state == "connected"
    assert status.refresh_token_expires_at == datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
    assert status.last_refresh_at is None


# ---- client: error table -------------------------------------------------------------


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (_problem(401, "INVALID_SERVICE_KEY"), InvalidServiceKey),
        (_problem(403, "SERVICE_KEY_DISABLED"), ServiceKeyDisabled),
        (_problem(403, "APP_NOT_ALLOWED"), AppNotAllowed),
        (_problem(503, "REAUTH_REQUIRED"), ReauthRequired),
        (_problem(503, "UPSTREAM_UNAVAILABLE"), TokenServiceUnavailable),
        (_problem(503, "ENCRYPTION_UNAVAILABLE"), TokenServiceUnavailable),
        (_problem(404, "NOT_FOUND"), UnexpectedAnswer),
        (httpx.Response(302, headers={"Location": "https://elsewhere.example.org/"}), UnexpectedAnswer),
        (_problem(429, "REFRESH_RATE_LIMITED", {"Retry-After": "30"}), RefreshRateLimited),
        (_problem(500, "INTERNAL"), TokenServiceUnavailable),
        (_problem(422, "VALIDATION_ERROR"), RequestRejected),
        (httpx.Response(200, text="not json"), InvalidTokenServiceResponse),
        (httpx.Response(200, json={"access_token": "x"}), InvalidTokenServiceResponse),
        (httpx.Response(200, json=[1]), InvalidTokenServiceResponse),
    ],
)
async def test_client_maps_error_rows(monkeypatch: pytest.MonkeyPatch, response: httpx.Response, expected: type[TokenServiceError]) -> None:
    with pytest.raises(expected) as exc_info:
        await _client_call(monkeypatch, response)
    assert type(exc_info.value) is expected or isinstance(exc_info.value, expected)
    assert "leaky-detail" not in str(exc_info.value)
    assert API_KEY not in str(exc_info.value)


async def test_disabled_key_is_not_reported_as_unknown_key(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ServiceKeyDisabled):
        await _client_call(monkeypatch, _problem(403, "SERVICE_KEY_DISABLED"))


async def test_422_is_a_generic_error_not_a_transient_one(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(TokenServiceError) as exc_info:
        await _client_call(monkeypatch, _problem(422, "VALIDATION_ERROR"))
    assert not isinstance(exc_info.value, TokenServiceUnavailable)
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "VALIDATION_ERROR"


async def test_rate_limit_carries_retry_after_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RefreshRateLimited) as exc_info:
        await _client_call(monkeypatch, _problem(429, "REFRESH_RATE_LIMITED", {"Retry-After": "42"}))
    assert exc_info.value.retry_after == 42.0


async def test_redirect_is_not_followed(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install(monkeypatch, lambda _r: httpx.Response(302, headers={"Location": "https://evil.example.org/steal"}))
    async with SchwabTokenServiceClient(URL, API_KEY) as client:
        with pytest.raises(TokenServiceError):
            await client.fetch_access_token()
    assert len(recorder.requests) == 1


async def test_timeout_and_connection_errors_are_transient(monkeypatch: pytest.MonkeyPatch) -> None:
    def timeout(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=httpx.Request("GET", URL, headers={"Authorization": f"Bearer {API_KEY}"}))

    def refused(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    for responder in (timeout, refused):
        _install(monkeypatch, responder)
        async with SchwabTokenServiceClient(URL, API_KEY) as client:
            with pytest.raises(TokenServiceUnavailable) as exc_info:
                await client.fetch_access_token()
        assert API_KEY not in str(exc_info.value)
        assert exc_info.value.__cause__ is None


async def test_client_rejects_disallowed_url_before_any_request(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body()))
    with pytest.raises(ValueError, match="https"):
        SchwabTokenServiceClient("http://tokens.example.com", API_KEY)
    with pytest.raises(ConfigurationError):
        await get_access_token("http://tokens.example.com", API_KEY)
    assert recorder.requests == []


# ---- redaction -----------------------------------------------------------------------


def test_repr_hides_api_key_and_token() -> None:
    client = SchwabTokenServiceClient(URL, API_KEY)
    assert API_KEY not in repr(client)
    token = token_service.AccessToken(access_token=ACCESS, expires_at=datetime.now(UTC))
    assert ACCESS not in repr(token)


def test_redact_headers() -> None:
    redacted = redact_headers({"Authorization": f"Bearer {API_KEY}", "Accept": "application/json", "Cookie": "a=b"})
    assert redacted == {"Authorization": "[REDACTED]", "Accept": "application/json", "Cookie": "[REDACTED]"}


async def test_no_secret_in_logs_or_domain_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_logger = MagicMock()
    monkeypatch.setattr(token_service, "logger", fake_logger)
    responses = iter([httpx.Response(200, json=_token_body()), _problem(401, "INVALID_SERVICE_KEY")])
    _install(monkeypatch, lambda _r: next(responses))
    await get_access_token(URL, API_KEY)
    monkeypatch.setattr(token_service.settings, "schwab_token_refresh_margin_seconds", 3000)
    with pytest.raises(ConfigurationError) as exc_info:
        await get_access_token(URL, API_KEY)
    assert API_KEY not in str(exc_info.value)
    fake_logger.error.assert_called_once()
    logged = repr(fake_logger.mock_calls)
    assert API_KEY not in logged
    assert ACCESS not in logged


# ---- domain mapping through the cache functions -------------------------------------


@pytest.mark.parametrize(
    ("response", "expected_type", "code"),
    [
        (_problem(503, "REAUTH_REQUIRED"), BrokerReauthorizationRequiredError, "SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED"),
        (_problem(401, "INVALID_SERVICE_KEY"), ConfigurationError, None),
        (_problem(403, "SERVICE_KEY_DISABLED"), ConfigurationError, None),
        (_problem(403, "APP_NOT_ALLOWED"), ConfigurationError, None),
        (_problem(503, "UPSTREAM_UNAVAILABLE"), UpstreamServiceUnavailableError, None),
        (_problem(429, "REFRESH_RATE_LIMITED", {"Retry-After": "5"}), UpstreamServiceUnavailableError, None),
        (_problem(502, "BAD_GATEWAY"), UpstreamServiceUnavailableError, None),
        (_problem(503, "ENCRYPTION_UNAVAILABLE"), UpstreamServiceUnavailableError, None),
        (_problem(422, "VALIDATION_ERROR"), ConfigurationError, None),
        (_problem(404, "NOT_FOUND"), ConfigurationError, None),
        (httpx.Response(302, headers={"Location": "https://elsewhere.example.org/"}), ConfigurationError, None),
    ],
)
async def test_get_access_token_maps_to_domain_errors(
    monkeypatch: pytest.MonkeyPatch, response: httpx.Response, expected_type: type[Exception], code: str | None
) -> None:
    _install(monkeypatch, lambda _r: response)
    with pytest.raises(expected_type) as exc_info:
        await get_access_token(URL, API_KEY)
    if code is not None:
        assert getattr(exc_info.value, "code", None) == code
        assert "token service" in str(exc_info.value).lower()
    if expected_type is ConfigurationError:
        assert type(exc_info.value) is ConfigurationError
    assert "leaky-detail" not in str(exc_info.value)


async def test_app_not_allowed_message_names_app(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, lambda _r: _problem(403, "APP_NOT_ALLOWED"))
    with pytest.raises(ConfigurationError, match="default"):
        await get_access_token(URL, API_KEY)


# ---- cache ---------------------------------------------------------------------------


async def test_ten_concurrent_callers_cause_one_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = asyncio.Event()

    async def slow_handler(request: httpx.Request) -> httpx.Response:
        recorder_calls.append(request)
        await gate.wait()
        return httpx.Response(200, json=_token_body())

    recorder_calls: list[httpx.Request] = []
    monkeypatch.setattr(token_service, "TOKEN_SERVICE_TRANSPORT", httpx.MockTransport(slow_handler))
    tasks = [asyncio.create_task(get_access_token(URL, API_KEY)) for _ in range(10)]
    await asyncio.sleep(0.05)
    gate.set()
    tokens = await asyncio.gather(*tasks)
    assert len(recorder_calls) == 1
    assert {t.access_token for t in tokens} == {ACCESS}


async def test_valid_token_is_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body(seconds=1800)))
    await get_access_token(URL, API_KEY)
    await get_access_token(URL, API_KEY)
    assert len(recorder.requests) == 1


async def test_token_inside_margin_is_renewed(monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = iter([_token_body(seconds=100, access="old"), _token_body(seconds=1800, access="new")])
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=next(bodies)))
    first = await get_access_token(URL, API_KEY)
    second = await get_access_token(URL, API_KEY)
    assert (first.access_token, second.access_token) == ("old", "new")
    assert len(recorder.requests) == 2


async def test_token_just_outside_margin_is_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body(seconds=130)))
    await get_access_token(URL, API_KEY)
    await get_access_token(URL, API_KEY)
    assert len(recorder.requests) == 1


async def test_transient_error_with_unexpired_cached_token_uses_it(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([httpx.Response(200, json=_token_body(seconds=100, access="cached")), _problem(503, "UPSTREAM_UNAVAILABLE")])
    _install(monkeypatch, lambda _r: next(responses))
    await get_access_token(URL, API_KEY)
    token = await get_access_token(URL, API_KEY)
    assert token.access_token == "cached"


async def test_transient_error_with_expired_cached_token_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([httpx.Response(200, json=_token_body(seconds=-10)), _problem(503, "UPSTREAM_UNAVAILABLE")])
    _install(monkeypatch, lambda _r: next(responses))
    await get_access_token(URL, API_KEY)
    with pytest.raises(UpstreamServiceUnavailableError):
        await get_access_token(URL, API_KEY)


async def test_different_api_keys_do_not_share_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_token_body(access=f"token-for-{request.headers['Authorization'].split()[-1]}"))

    recorder = _install(monkeypatch, respond)
    one = await get_access_token(URL, "key-one")
    two = await get_access_token(URL, "key-two")
    again = await get_access_token(URL, "key-one")
    assert (one.access_token, two.access_token, again.access_token) == ("token-for-key-one", "token-for-key-two", "token-for-key-one")
    assert len(recorder.requests) == 2
    assert all("key-one" not in str(k) and "key-two" not in str(k) for k in token_service._TOKEN_CACHE)


async def test_different_urls_and_app_ids_do_not_share_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body()))
    await get_access_token(URL, API_KEY)
    await get_access_token("https://other.example.com", API_KEY)
    monkeypatch.setattr(token_service.settings, "schwab_token_service_app_id", "second")
    await get_access_token(URL, API_KEY)
    assert len(recorder.requests) == 3


async def test_key_rejection_discards_cached_token(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([httpx.Response(200, json=_token_body(seconds=100)), _problem(403, "APP_NOT_ALLOWED"), httpx.Response(200, json=_token_body(seconds=100))])
    recorder = _install(monkeypatch, lambda _r: next(responses))
    await get_access_token(URL, API_KEY)
    with pytest.raises(ConfigurationError):
        await get_access_token(URL, API_KEY)
    assert token_service.cache_key(URL, API_KEY) not in token_service._TOKEN_CACHE
    await get_access_token(URL, API_KEY)
    assert len(recorder.requests) == 3


async def test_reauth_required_keeps_nothing_and_next_attempt_asks_again(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([_problem(503, "REAUTH_REQUIRED"), httpx.Response(200, json=_token_body())])
    recorder = _install(monkeypatch, lambda _r: next(responses))
    with pytest.raises(BrokerReauthorizationRequiredError):
        await get_access_token(URL, API_KEY)
    assert (await get_access_token(URL, API_KEY)).access_token == ACCESS
    assert len(recorder.requests) == 2


async def test_force_refresh_replaces_cached_token(monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = iter([_token_body(access="old"), _token_body(access="new")])
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=next(bodies)))
    old = await get_access_token(URL, API_KEY)
    new = await force_refresh_access_token(URL, API_KEY, old)
    assert new.access_token == "new"
    assert (await get_access_token(URL, API_KEY)).access_token == "new"
    assert json.loads(recorder.requests[1].content) == {"rejected_expires_at": old.expires_at_raw}


async def test_force_refresh_rate_limited_is_upstream_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([httpx.Response(200, json=_token_body()), _problem(429, "REFRESH_RATE_LIMITED", {"Retry-After": "7"})])
    _install(monkeypatch, lambda _r: next(responses))
    old = await get_access_token(URL, API_KEY)
    with pytest.raises(UpstreamServiceUnavailableError):
        await force_refresh_access_token(URL, API_KEY, old)


# ---- review fixes: InvalidURL, deadline, size limit, backoff, cooldown, memory ----------


async def test_invalid_url_error_from_httpx_is_transient_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body()))
    async with SchwabTokenServiceClient(URL, API_KEY) as client:

        async def boom(*_a: object, **_k: object) -> httpx.Response:
            raise httpx.InvalidURL("bad url with " + API_KEY)

        monkeypatch.setattr(client._http, "send", boom)
        with pytest.raises(TokenServiceUnavailable) as exc_info:
            await client.fetch_access_token()
    assert API_KEY not in str(exc_info.value)


async def test_overall_deadline_covers_a_slow_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_service.settings, "schwab_token_service_timeout_seconds", 0.2)

    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[no-untyped-def]
            yield b"{"
            await asyncio.sleep(2)
            yield b"}"

    monkeypatch.setattr(token_service, "TOKEN_SERVICE_TRANSPORT", httpx.MockTransport(lambda _r: httpx.Response(200, stream=SlowStream())))
    started = asyncio.get_running_loop().time()
    with pytest.raises(UpstreamServiceUnavailableError):
        await get_access_token(URL, API_KEY)
    assert asyncio.get_running_loop().time() - started < 1.5


async def test_oversized_response_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    big = {"access_token": "x" * (token_service.MAX_RESPONSE_BYTES + 10), "expires_at": _iso(datetime.now(UTC) + timedelta(hours=1)), "app_key": "k"}
    _install(monkeypatch, lambda _r: httpx.Response(200, json=big))
    async with SchwabTokenServiceClient(URL, API_KEY) as client:
        with pytest.raises(InvalidTokenServiceResponse):
            await client.fetch_access_token()


async def test_response_just_below_the_limit_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    body = _token_body()
    body["access_token"] = "x" * 60000
    _install(monkeypatch, lambda _r: httpx.Response(200, json=body))
    async with SchwabTokenServiceClient(URL, API_KEY) as client:
        assert len((await client.fetch_access_token()).access_token) == 60000


async def test_parallel_callers_during_an_outage_cause_one_request(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install(monkeypatch, lambda _r: _problem(503, "UPSTREAM_UNAVAILABLE"))
    results = await asyncio.gather(*(get_access_token(URL, API_KEY) for _ in range(10)), return_exceptions=True)
    assert all(isinstance(r, UpstreamServiceUnavailableError) for r in results)
    assert len(recorder.requests) == 1
    with pytest.raises(UpstreamServiceUnavailableError):
        await get_access_token(URL, API_KEY)
    assert len(recorder.requests) == 1


async def test_failure_backoff_elapses(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([_problem(503, "UPSTREAM_UNAVAILABLE"), httpx.Response(200, json=_token_body())])
    recorder = _install(monkeypatch, lambda _r: next(responses))
    monkeypatch.setattr(token_service, "FAILURE_BACKOFF_SECONDS", 0.05)
    with pytest.raises(UpstreamServiceUnavailableError):
        await get_access_token(URL, API_KEY)
    await asyncio.sleep(0.1)
    assert (await get_access_token(URL, API_KEY)).access_token == ACCESS
    assert len(recorder.requests) == 2


async def test_rate_limit_sets_cooldown_and_exposes_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([httpx.Response(200, json=_token_body(access="old")), _problem(429, "REFRESH_RATE_LIMITED", {"Retry-After": "7"})])
    recorder = _install(monkeypatch, lambda _r: next(responses))
    old = await get_access_token(URL, API_KEY)
    with pytest.raises(UpstreamServiceUnavailableError) as first:
        await force_refresh_access_token(URL, API_KEY, old)
    assert first.value.retry_after == 7
    assert "7 seconds" in str(first.value)
    with pytest.raises(UpstreamServiceUnavailableError) as second:
        await force_refresh_access_token(URL, API_KEY, old)
    assert second.value.retry_after is not None
    assert 1 <= second.value.retry_after <= 7
    assert len(recorder.requests) == 2


async def test_rate_limit_without_retry_after_still_cools_down(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([httpx.Response(200, json=_token_body()), _problem(429, "REFRESH_RATE_LIMITED")])
    recorder = _install(monkeypatch, lambda _r: next(responses))
    old = await get_access_token(URL, API_KEY)
    for _ in range(2):
        with pytest.raises(UpstreamServiceUnavailableError):
            await force_refresh_access_token(URL, API_KEY, old)
    assert len(recorder.requests) == 2


async def test_force_refresh_returns_newer_cached_token_without_request(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body(seconds=1800, access="newer")))
    newer = await get_access_token(URL, API_KEY)
    rejected = token_service.AccessToken(access_token="stale", expires_at=newer.expires_at - timedelta(minutes=20))
    assert await force_refresh_access_token(URL, API_KEY, rejected) is newer
    assert len(recorder.requests) == 1


async def test_force_refresh_of_the_current_token_still_calls_the_service(monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = iter([_token_body(access="a"), _token_body(access="b")])
    recorder = _install(monkeypatch, lambda _r: httpx.Response(200, json=next(bodies)))
    current = await get_access_token(URL, API_KEY)
    assert (await force_refresh_access_token(URL, API_KEY, current)).access_token == "b"
    assert len(recorder.requests) == 2


async def test_locks_are_released_and_expired_entries_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body(seconds=-5)))
    await get_access_token(URL, API_KEY)
    assert token_service._KEY_LOCKS == {}
    assert token_service._TOKEN_CACHE == {}
    token_service._TOKEN_CACHE[token_service.cache_key(URL, API_KEY)] = token_service.AccessToken(
        access_token="stale", expires_at=datetime.now(UTC) - timedelta(seconds=1)
    )
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body(seconds=1800)))
    await get_access_token(URL, "another-key")
    assert token_service.cache_key(URL, API_KEY) not in token_service._TOKEN_CACHE
    assert token_service._KEY_LOCKS == {}


async def test_cache_size_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_token_body()))
    monkeypatch.setattr(token_service, "MAX_CACHE_ENTRIES", 5)
    for i in range(12):
        await get_access_token(URL, f"key-{i}")
    assert len(token_service._TOKEN_CACHE) <= 5
    assert token_service.cache_key(URL, "key-11") in token_service._TOKEN_CACHE


@pytest.mark.parametrize("raw", ["inf", "-inf", "nan", "Infinity", "1e999"])
async def test_non_finite_retry_after_is_ignored(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    with pytest.raises(RefreshRateLimited) as exc_info:
        await _client_call(monkeypatch, _problem(429, "REFRESH_RATE_LIMITED", {"Retry-After": raw}))
    assert exc_info.value.retry_after is None


@pytest.mark.parametrize(
    ("raw", "expected"), [("-5", 0.0), ("1e9", token_service.MAX_RETRY_AFTER_SECONDS), ("99999999", token_service.MAX_RETRY_AFTER_SECONDS), ("12", 12.0)]
)
async def test_retry_after_is_clamped(monkeypatch: pytest.MonkeyPatch, raw: str, expected: float) -> None:
    with pytest.raises(RefreshRateLimited) as exc_info:
        await _client_call(monkeypatch, _problem(429, "REFRESH_RATE_LIMITED", {"Retry-After": raw}))
    assert exc_info.value.retry_after == expected


@pytest.mark.parametrize("raw", ["inf", "nan", "1e999", "1e9"])
async def test_hostile_retry_after_never_crashes_and_cooldown_is_bounded(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    responses = iter([httpx.Response(200, json=_token_body()), _problem(429, "REFRESH_RATE_LIMITED", {"Retry-After": raw})])
    _install(monkeypatch, lambda _r: next(responses))
    old = await get_access_token(URL, API_KEY)
    with pytest.raises(UpstreamServiceUnavailableError) as first:
        await force_refresh_access_token(URL, API_KEY, old)
    assert first.value.retry_after is None or first.value.retry_after <= token_service.MAX_RETRY_AFTER_SECONDS
    with pytest.raises(UpstreamServiceUnavailableError) as second:
        await force_refresh_access_token(URL, API_KEY, old)
    assert second.value.retry_after is not None
    assert second.value.retry_after <= token_service.MAX_RETRY_AFTER_SECONDS


async def test_validation_error_is_not_transient_not_cached_and_logged(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_logger = MagicMock()
    monkeypatch.setattr(token_service, "logger", fake_logger)
    recorder = _install(monkeypatch, lambda _r: _problem(422, "VALIDATION_ERROR"))
    for _ in range(2):
        with pytest.raises(ConfigurationError) as exc_info:
            await get_access_token(URL, API_KEY)
        assert type(exc_info.value) is ConfigurationError
        assert "try again" not in str(exc_info.value).lower()
        assert "later" not in str(exc_info.value).lower()
    assert len(recorder.requests) == 2
    assert fake_logger.error.call_count == 2


async def test_validation_error_does_not_fall_back_to_a_cached_token(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([httpx.Response(200, json=_token_body(seconds=100)), _problem(422, "VALIDATION_ERROR")])
    _install(monkeypatch, lambda _r: next(responses))
    await get_access_token(URL, API_KEY)
    with pytest.raises(ConfigurationError):
        await get_access_token(URL, API_KEY)


async def test_encryption_unavailable_is_transient_and_uses_a_valid_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([httpx.Response(200, json=_token_body(seconds=100, access="cached")), _problem(503, "ENCRYPTION_UNAVAILABLE")])
    _install(monkeypatch, lambda _r: next(responses))
    await get_access_token(URL, API_KEY)
    assert (await get_access_token(URL, API_KEY)).access_token == "cached"


async def test_unexpected_answer_names_the_status_and_the_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, lambda _r: _problem(404, "NOT_FOUND"))
    with pytest.raises(ConfigurationError, match=r"HTTP 404.*URL"):
        await get_access_token(URL, API_KEY)
