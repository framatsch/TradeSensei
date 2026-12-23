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

"""Unit tests for FlexImportService and module-level helpers."""

from __future__ import annotations

import socket
import xml.etree.ElementTree as ET
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.core.exceptions import ConfigurationError, FlexAPIError, FlexConnectionError, RateLimitError, UpstreamServiceUnavailableError
from app.services.brokers.contracts import SyncWindow
from app.services.brokers.ibkr.adapter import IBKRConnection, IBKRRemoteSync
from app.services.flex_import_service import (
    FlexImportService,
    _parse_wait_time,
    _text,
    is_transient_send_request_error,
)

pytestmark = pytest.mark.asyncio

# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


async def test_text_returns_none_for_none_element():
    assert _text(None) is None


async def test_text_returns_none_for_element_with_no_text():
    elem = ET.Element("Test")
    assert _text(elem) is None


async def test_text_strips_whitespace():
    elem = ET.Element("Test")
    elem.text = "  hello  "
    assert _text(elem) == "hello"


async def test_text_returns_none_for_empty_string():
    elem = ET.Element("Test")
    elem.text = "   "
    assert _text(elem) is None


async def test_parse_wait_time_extracts_minutes():
    msg = "Please try again in 15 minutes"
    assert _parse_wait_time(msg) == 15 * 60


async def test_parse_wait_time_defaults_when_no_match():
    assert _parse_wait_time("Some other error") == 900


async def test_parse_wait_time_case_insensitive():
    msg = "Please try again in 5 Minutes"
    assert _parse_wait_time(msg) == 300


async def test_is_transient_detects_known_messages():
    assert is_transient_send_request_error("Statement could not be generated at this time") is True
    assert is_transient_send_request_error("Please try again shortly") is True


async def test_is_transient_returns_false_for_unknown_error():
    assert is_transient_send_request_error("Rate limit exceeded") is False


# ---------------------------------------------------------------------------
# FlexImportService helpers
# ---------------------------------------------------------------------------


def _make_service() -> FlexImportService:
    svc = FlexImportService.__new__(FlexImportService)
    svc._token = "test-token"
    svc._timeout = 30
    return svc


async def test_fetch_flex_report_returns_xml_bytes():
    svc = _make_service()

    with patch.object(svc, "_fetch_flex_xml", new=AsyncMock(return_value="<xml/>")):
        payload = await svc.fetch_flex_report(query_id="123")

    assert payload == b"<xml/>"


# ---------------------------------------------------------------------------
# _send_request_once
# ---------------------------------------------------------------------------


async def test_send_request_once_raises_on_http_error():
    svc = _make_service()

    import httpx

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=httpx.RequestError("connection error"))

    with pytest.raises(FlexAPIError, match="HTTP error"):
        await svc._send_request_once(mock_client, "https://example.com", {})


async def test_send_request_once_raises_on_invalid_xml():
    svc = _make_service()

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.text = "not valid xml"

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=mock_response)

    with pytest.raises(FlexAPIError, match="Invalid XML"):
        await svc._send_request_once(mock_client, "https://example.com", {})


async def test_send_request_once_raises_rate_limit_on_1018():
    svc = _make_service()

    xml = """<FlexStatementResponse>
    <Status>Fail</Status>
    <ErrorCode>1018</ErrorCode>
    <ErrorMessage>Please try again in 15 minutes</ErrorMessage>
    </FlexStatementResponse>"""

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.text = xml

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=mock_response)

    with pytest.raises(RateLimitError) as exc_info:
        await svc._send_request_once(mock_client, "https://example.com", {})

    assert exc_info.value.wait_seconds == 900  # 15 * 60


async def test_send_request_once_does_not_treat_1019_as_rate_limit():
    svc = _make_service()

    xml = """<FlexStatementResponse>
    <Status>Fail</Status>
    <ErrorCode>1019</ErrorCode>
    <ErrorMessage>Statement generation in progress</ErrorMessage>
    </FlexStatementResponse>"""

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.text = xml

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=mock_response)

    with pytest.raises(FlexAPIError, match="Statement generation in progress") as exc_info:
        await svc._send_request_once(mock_client, "https://example.com", {})

    assert not isinstance(exc_info.value, RateLimitError)


async def test_send_request_once_raises_flex_api_error_on_failure():
    svc = _make_service()

    xml = """<FlexStatementResponse>
    <Status>Fail</Status>
    <ErrorCode>9999</ErrorCode>
    <ErrorMessage>Some error</ErrorMessage>
    </FlexStatementResponse>"""

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.text = xml

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=mock_response)

    with pytest.raises(FlexAPIError, match="Some error"):
        await svc._send_request_once(mock_client, "https://example.com", {})


async def test_send_request_once_raises_when_no_reference_code():
    svc = _make_service()

    xml = """<FlexStatementResponse>
    <Status>Success</Status>
    <ReferenceCode></ReferenceCode>
    </FlexStatementResponse>"""

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.text = xml

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=mock_response)

    with pytest.raises(FlexAPIError, match="missing ReferenceCode"):
        await svc._send_request_once(mock_client, "https://example.com", {})


async def test_send_request_once_returns_reference_code_on_success():
    svc = _make_service()

    xml = """<FlexStatementResponse>
    <Status>Success</Status>
    <ReferenceCode>REF123</ReferenceCode>
    </FlexStatementResponse>"""

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.text = xml

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=mock_response)

    result = await svc._send_request_once(mock_client, "https://example.com", {})
    assert result == "REF123"


# ---------------------------------------------------------------------------
# _poll_report
# ---------------------------------------------------------------------------


async def test_poll_report_returns_xml_when_ready():
    svc = _make_service()

    xml = """<FlexQueryResponse><FlexStatements><Trade/></FlexStatements></FlexQueryResponse>"""

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.text = xml

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=mock_response)

    with patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()):
        result = await svc._poll_report(mock_client, "REF123")

    assert "FlexQueryResponse" in result


async def test_poll_report_raises_on_non_1019_error():
    svc = _make_service()

    xml = """<FlexStatementResponse>
    <Status>Fail</Status>
    <ErrorCode>9999</ErrorCode>
    <ErrorMessage>Fatal error</ErrorMessage>
    </FlexStatementResponse>"""

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.text = xml

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=mock_response)

    with patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()), pytest.raises(FlexAPIError, match="Fatal error"):
        await svc._poll_report(mock_client, "REF123")


async def test_poll_report_continues_on_1019_and_respects_10s_interval():
    svc = _make_service()

    in_progress = MagicMock()
    in_progress.raise_for_status = MagicMock()
    in_progress.text = """<FlexStatementResponse>
    <Status>Warn</Status>
    <ErrorCode>1019</ErrorCode>
    <ErrorMessage>Statement generation in progress</ErrorMessage>
    </FlexStatementResponse>"""

    ready = MagicMock()
    ready.raise_for_status = MagicMock()
    ready.text = """<FlexQueryResponse><FlexStatements><Trade/></FlexStatements></FlexQueryResponse>"""

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=[in_progress, ready])

    with patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()) as mock_sleep:
        result = await svc._poll_report(mock_client, "REF123")

    assert "FlexQueryResponse" in result
    assert mock_client.get.await_count == 2
    assert [call.args[0] for call in mock_sleep.await_args_list] == [10, 10]


async def test_poll_report_raises_rate_limit_on_1018():
    svc = _make_service()

    xml = """<FlexStatementResponse>
    <Status>Warn</Status>
    <ErrorCode>1018</ErrorCode>
    <ErrorMessage>Too many requests. Please try again in 5 minutes</ErrorMessage>
    </FlexStatementResponse>"""

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.text = xml

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=mock_response)

    with patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()), pytest.raises(RateLimitError) as exc_info:
        await svc._poll_report(mock_client, "REF123")

    assert exc_info.value.wait_seconds == 300
    assert mock_client.get.await_count == 1


async def test_poll_report_raises_timeout_after_max_attempts():
    svc = _make_service()

    # Return 1019 (still generating) every time
    xml = """<FlexStatementResponse>
    <Status>Warn</Status>
    <ErrorCode>1019</ErrorCode>
    <ErrorMessage>Still generating</ErrorMessage>
    </FlexStatementResponse>"""

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.text = xml

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=mock_response)

    with (
        patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()) as mock_sleep,
        pytest.raises(FlexAPIError, match="not ready after 6 polling attempts"),
    ):
        await svc._poll_report(mock_client, "REF123")

    assert mock_sleep.await_count == 6
    assert all(call.args[0] == 10 for call in mock_sleep.await_args_list)


@pytest.mark.parametrize(
    ("days_ago", "expected_period"),
    [
        (7, "7"),
        (400, "365"),
        (0, "1"),
        (-3, "1"),
    ],
)
async def test_send_request_converts_from_date_to_clamped_period_days(days_ago: int, expected_period: str):
    from datetime import UTC, datetime, timedelta

    svc = _make_service()
    mock_client = AsyncMock()
    from_date = (datetime.now(UTC).date() - timedelta(days=days_ago)).strftime("%Y%m%d")

    with patch.object(svc, "_send_request_once", new=AsyncMock(return_value="REF1")) as mock_once:
        await svc._send_request(mock_client, "query-1", from_date)

    params = mock_once.await_args.kwargs["params"]
    assert params["p"] == expected_period


async def test_send_request_omits_period_when_from_date_is_none():
    svc = _make_service()
    mock_client = AsyncMock()

    with patch.object(svc, "_send_request_once", new=AsyncMock(return_value="REF1")) as mock_once:
        await svc._send_request(mock_client, "query-1", None)

    assert "p" not in mock_once.await_args.kwargs["params"]


async def test_send_request_and_poll_strip_urls_and_tokens_from_http_errors():
    dummy_token = "DUMMY_FLEX_TOKEN_SECRET_999"
    svc = _make_service()
    svc._token = dummy_token

    request = httpx.Request("GET", f"https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest?t={dummy_token}&q=123")
    response = httpx.Response(403, request=request)
    status_error = httpx.HTTPStatusError("403 Forbidden", request=request, response=response)

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=status_error)

    with pytest.raises(FlexAPIError) as send_exc:
        await svc._send_request_once(mock_client, "https://example.com", {"t": dummy_token})
    assert "403" in str(send_exc.value)
    assert dummy_token not in str(send_exc.value)
    assert "https://" not in str(send_exc.value)
    assert send_exc.value.__cause__ is None

    with patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()), pytest.raises(FlexAPIError) as poll_exc:
        await svc._poll_report(mock_client, "REF123")
    assert "403" in str(poll_exc.value)
    assert dummy_token not in str(poll_exc.value)
    assert "https://" not in str(poll_exc.value)
    assert poll_exc.value.__cause__ is None

    connect_error = httpx.ConnectError(f"failed connecting to https://example.com?t={dummy_token}", request=request)
    mock_client.get = AsyncMock(side_effect=connect_error)
    with patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()), pytest.raises(FlexConnectionError) as conn_exc:
        await svc._send_request_once(mock_client, "https://example.com", {"t": dummy_token})
    assert dummy_token not in str(conn_exc.value)
    assert "https://" not in str(conn_exc.value)
    assert conn_exc.value.__cause__ is None


async def test_fetch_uses_documented_flex_endpoints_and_period_parameter():
    """The legacy servlet URL rejects period overrides with error 1001."""
    from datetime import UTC, datetime, timedelta

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text=_SEND_SUCCESS_XML if len(requests) == 1 else "<FlexQueryResponse/>")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    from_date = (datetime.now(UTC).date() - timedelta(days=8)).strftime("%Y%m%d")
    with (
        patch("app.services.flex_import_service.httpx.AsyncClient", return_value=client),
        patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()),
    ):
        await FlexImportService("token-1").fetch_flex_report(query_id="query-1", from_date=from_date)

    base = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService"
    assert [str(r.url) for r in requests] == [
        f"{base}/SendRequest?t=token-1&q=query-1&v=3&p=8",
        f"{base}/GetStatement?t=token-1&q=REF1&v=3",
    ]


_SEND_SUCCESS_XML = "<FlexStatementResponse><Status>Success</Status><ReferenceCode>REF1</ReferenceCode></FlexStatementResponse>"


def _connect_error() -> httpx.ConnectError:
    """A DNS failure as httpx reports it, with a token in its own message."""
    error = httpx.ConnectError("failed for https://example.com?t=DUMMY_FLEX_TOKEN_SECRET_999")
    error.__cause__ = socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")
    return error


def _success_response() -> httpx.Response:
    return httpx.Response(200, text=_SEND_SUCCESS_XML, request=httpx.Request("GET", "https://example.com"))


@pytest.mark.parametrize("error", [_connect_error(), httpx.ConnectTimeout("timed out")])
async def test_connect_failure_is_retried_and_recovers(error: httpx.TransportError, caplog: pytest.LogCaptureFixture):
    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=[error, _success_response()])

    with patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()):
        ref = await _make_service()._send_request(mock_client, "query-1", None)

    assert ref == "REF1"
    assert mock_client.get.await_count == 2
    assert type(error).__name__ in caplog.text


async def test_connect_failure_gives_up_and_logs_cause_without_token(caplog: pytest.LogCaptureFixture):
    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=_connect_error())

    with (
        patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()),
        pytest.raises(FlexConnectionError, match=r"could not be reached \(ConnectError\)"),
    ):
        await _make_service()._send_request(mock_client, "query-1", None)

    assert mock_client.get.await_count == 3
    assert "Temporary failure in name resolution" in caplog.text
    assert "DUMMY_FLEX_TOKEN_SECRET_999" not in caplog.text


@pytest.mark.parametrize("error", [httpx.ReadTimeout("read"), httpx.ReadError("reset"), httpx.RemoteProtocolError("closed")])
async def test_errors_after_connecting_are_not_retried(error: httpx.TransportError):
    """IBKR may have received the request, so repeating it risks the account lockout."""
    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=error)

    with pytest.raises(FlexAPIError) as caught:
        await _make_service()._send_request(mock_client, "query-1", None)

    assert not isinstance(caught.value, FlexConnectionError)
    assert mock_client.get.await_count == 1


async def test_ibkr_adapter_reports_connection_failure_as_unavailable():
    credentials = {"ibkr_flex_token": "token-1", "ibkr_flex_query_id": "query-1"}
    fetch = "app.services.flex_import_service.FlexImportService.fetch_flex_report"

    with patch(fetch, AsyncMock(side_effect=FlexConnectionError("IBKR could not be reached"))):
        with pytest.raises(UpstreamServiceUnavailableError, match="could not be reached"):
            await IBKRConnection().test(credentials, None, AsyncMock())
        with (
            patch("app.services.brokers.ibkr.adapter.resolve_property", return_value="value"),
            pytest.raises(UpstreamServiceUnavailableError, match="could not be reached"),
        ):
            await IBKRRemoteSync().fetch(MagicMock(), SyncWindow(days=7, from_date=None), AsyncMock())

    with patch(fetch, AsyncMock(side_effect=FlexAPIError("Token is invalid."))), pytest.raises(ConfigurationError) as caught:
        await IBKRConnection().test(credentials, None, AsyncMock())
    assert not isinstance(caught.value, UpstreamServiceUnavailableError)


async def test_configure_logging_sets_httpx_to_warning(caplog: pytest.LogCaptureFixture):
    import logging

    from app.core.logging import configure_uvicorn_logging

    configure_uvicorn_logging()
    httpx_logger = logging.getLogger("httpx")
    assert httpx_logger.level == logging.WARNING

    dummy_token = "DUMMY_FLEX_TOKEN_SECRET_999"
    with caplog.at_level(logging.WARNING, logger="httpx"):
        httpx_logger.info("HTTP Request: GET https://example.com?t=%s", dummy_token)

    assert dummy_token not in caplog.text


# ---------------------------------------------------------------------------
# _send_request — no in-process retry
# ---------------------------------------------------------------------------


async def test_send_request_propagates_rate_limit_immediately():
    svc = _make_service()

    mock_client = AsyncMock()

    with patch.object(svc, "_send_request_once", side_effect=RateLimitError("rate limited", 900)), pytest.raises(RateLimitError):
        await svc._send_request(mock_client, "query-1", None)


async def test_send_request_does_not_retry_transient_error():
    """A transient generation error must surface on the first attempt.

    Regression guard: retrying in-process within seconds was observed to
    itself trip IBKR's "Too many failed attempts" account-level lockout.
    """
    svc = _make_service()
    mock_client = AsyncMock()

    call_count = 0

    async def _flaky(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        raise FlexAPIError("statement could not be generated at this time")

    with (
        patch.object(svc, "_send_request_once", side_effect=_flaky),
        patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()) as mock_sleep,
        pytest.raises(FlexAPIError, match="statement could not be generated"),
    ):
        await svc._send_request(mock_client, "query-1", None)

    assert call_count == 1
    mock_sleep.assert_not_awaited()
