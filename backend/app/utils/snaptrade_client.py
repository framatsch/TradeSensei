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


"""Async HTTP client for the SnapTrade API using a Personal key.

Requests are signed with HMAC-SHA256 over the canonical JSON
``{"content", "path", "query"}`` keyed with the consumer key. No SnapTrade
``userId`` / ``userSecret`` is involved. The client only fetches payloads; it
never parses, aggregates or persists trades.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import random
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any, Final
from urllib.parse import urlencode

import httpx

from app.core.exceptions import BrokerReauthorizationRequiredError, ConfigurationError, UpstreamServiceUnavailableError

logger = logging.getLogger(__name__)

SNAPTRADE_BASE_URL: Final = "https://api.snaptrade.com"
# SnapTrade serves canonical root paths; the legacy /api/v1 prefix is deprecated and some endpoints return 410 there.
SNAPTRADE_API_PREFIX: Final = ""
SNAPTRADE_PAGE_LIMIT: Final = 1000
SNAPTRADE_ORDERS_LOOKBACK_DAYS: Final = 90
SNAPTRADE_RATE_LIMIT_CALLS: Final = 10
SNAPTRADE_RATE_LIMIT_WINDOW_SECONDS: Final = 60.0
SNAPTRADE_MAX_RETRIES: Final = 3
SNAPTRADE_MAX_TOTAL_WAIT_SECONDS: Final = 90.0
SNAPTRADE_BACKOFF_BASE_SECONDS: Final = 2.0
SNAPTRADE_REQUEST_TIMEOUT_SECONDS: Final = 30.0
SNAPTRADE_REAUTH_CODES: Final = frozenset({"3003", "3019"})
SNAPTRADE_AUTHORIZATION_EXPIRED_CODE: Final = "SNAPTRADE_AUTHORIZATION_EXPIRED"

_HTTP_PAYMENT_REQUIRED: Final = 402
_HTTP_NOT_FOUND: Final = 404
_HTTP_TOO_MANY_REQUESTS: Final = 429
_HTTP_SERVER_ERROR: Final = 500
_HTTP_UNAUTHORIZED: Final = 401

SleepFn = Callable[[float], Awaitable[None]]

# Process-local call timestamps per (client_id, account_id); the 429 handling is the backstop.
_CALL_LOG: dict[tuple[str, str], deque[float]] = defaultdict(deque)
_CALL_LOCKS: dict[tuple[str, str], asyncio.Lock] = {}


class SnapTradeAuthorizationNotFoundError(ConfigurationError):
    """Raised when a SnapTrade authorization (brokerage connection) no longer exists."""


def build_signature(consumer_key: str, *, path: str, query: str, content: object | None) -> str:
    """Return the base64 HMAC-SHA256 signature for a SnapTrade request.

    Args:
        consumer_key: Personal consumer key.
        path: Request path including the ``/api/v1`` prefix.
        query: Query string exactly as sent (without ``?``).
        content: JSON body, or ``None`` for GET / empty bodies.

    Returns:
        The base64-encoded signature for the ``Signature`` header.
    """
    sig_object = {"content": content, "path": path, "query": query}
    sig_content = json.dumps(sig_object, sort_keys=True, separators=(",", ":"))
    digest = hmac.new(consumer_key.encode(), sig_content.encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


class SnapTradeClient:
    """Minimal async SnapTrade client (Personal key, no user secret)."""

    def __init__(
        self,
        client_id: str,
        consumer_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: SleepFn = asyncio.sleep,
        base_url: str = SNAPTRADE_BASE_URL,
    ) -> None:
        """Create a client.

        Args:
            client_id: SnapTrade client ID.
            consumer_key: SnapTrade consumer key (never logged).
            transport: Optional httpx transport (tests).
            sleep: Awaitable sleep function (tests).
            base_url: API root URL.
        """
        self._client_id = client_id
        self._consumer_key = consumer_key
        self._transport = transport
        self._sleep = sleep
        self._base_url = base_url
        self._waited_total = 0.0

    async def list_accounts(self) -> list[dict[str, Any]]:
        """Return all brokerage sub-accounts visible to the key."""
        data = await self._request("GET", "/accounts/all")
        results = data.get("results") if isinstance(data, dict) else None
        institutions = {str(a.get("id")): _institution_name(a) for a in await self.list_authorizations()}
        accounts: list[dict[str, Any]] = []
        for item in _as_list(results):
            if item.get("kind", "investment") != "investment":
                continue
            connection_id = item.get("connection_id")
            accounts.append(
                {
                    "id": item.get("id"),
                    "brokerage_authorization": connection_id,
                    "institution_name": institutions.get(str(connection_id)),
                    "name": item.get("display_name"),
                    "number": item.get("masked_account_number"),
                }
            )
        return accounts

    async def list_authorizations(self) -> list[dict[str, Any]]:
        """Return all brokerage connections (authorizations)."""
        data = await self._request("GET", "/authorizations")
        return _as_list(data)

    async def get_authorization(self, authorization_id: str) -> dict[str, Any]:
        """Return one authorization.

        Raises:
            SnapTradeAuthorizationNotFoundError: If it was deleted at SnapTrade.
        """
        try:
            data = await self._request("GET", f"/authorizations/{authorization_id}")
        except _NotFoundError as exc:
            raise SnapTradeAuthorizationNotFoundError(f"SnapTrade authorization {authorization_id} no longer exists.") from exc
        if not isinstance(data, dict):
            raise UpstreamServiceUnavailableError("SnapTrade returned an unexpected authorization payload.")
        return data

    async def login_url(self, reconnect: str | None = None) -> str:
        """Return a Connection Portal URL (valid for about five minutes).

        Args:
            reconnect: Authorization ID to reconnect instead of creating a new connection.
        """
        body: dict[str, Any] = {"connectionType": "read"}
        if reconnect:
            body["reconnect"] = reconnect
        data = await self._request("POST", "/snapTrade/login", body=body)
        if isinstance(data, dict):
            uri = data.get("redirectURI") or data.get("redirect_uri")
            if isinstance(uri, str) and uri:
                return uri
        raise UpstreamServiceUnavailableError("SnapTrade did not return a connection portal URL.")

    async def get_transactions(self, account_id: str, start: date | None, end: date | None) -> list[dict[str, Any]]:
        """Return all transactions of ``account_id`` merged across pages."""
        transactions: list[dict[str, Any]] = []
        offset = 0
        while True:
            query: dict[str, str] = {"offset": str(offset), "limit": str(SNAPTRADE_PAGE_LIMIT)}
            if start is not None:
                query["startDate"] = start.isoformat()
            if end is not None:
                query["endDate"] = end.isoformat()
            data = await self._request("GET", f"/accounts/{account_id}/transactions", query=query, throttle_key=account_id)
            if not isinstance(data, dict):
                raise UpstreamServiceUnavailableError("SnapTrade returned an unexpected transactions payload.")
            page = data.get("data")
            if not isinstance(page, list):
                raise UpstreamServiceUnavailableError("SnapTrade transactions payload is missing 'data'.")
            transactions.extend(item for item in page if isinstance(item, dict))
            pagination = data.get("pagination")
            total = pagination.get("total") if isinstance(pagination, dict) else None
            offset += SNAPTRADE_PAGE_LIMIT
            if not page or not isinstance(total, int) or offset >= total:
                return transactions

    async def get_orders(self, account_id: str, days: int = SNAPTRADE_ORDERS_LOOKBACK_DAYS) -> list[dict[str, Any]]:
        """Return recent orders of ``account_id`` from SnapTrade's v2 orders endpoint."""
        data = await self._request(
            "GET",
            f"/accounts/{account_id}/orders/v2",
            query={"days": str(days)},
            throttle_key=account_id,
        )
        if isinstance(data, dict):
            orders = data.get("orders")
            if not isinstance(orders, list):
                raise UpstreamServiceUnavailableError("SnapTrade orders payload is missing 'orders'.")
            return [item for item in orders if isinstance(item, dict)]
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        raise UpstreamServiceUnavailableError("SnapTrade returned an unexpected orders payload.")

    async def _throttle(self, account_id: str) -> None:
        key = (self._client_id, account_id)
        lock = _CALL_LOCKS.setdefault(key, asyncio.Lock())
        async with lock:
            log = _CALL_LOG[key]
            now = time.monotonic()
            while log and now - log[0] >= SNAPTRADE_RATE_LIMIT_WINDOW_SECONDS:
                log.popleft()
            if len(log) >= SNAPTRADE_RATE_LIMIT_CALLS:
                wait = SNAPTRADE_RATE_LIMIT_WINDOW_SECONDS - (now - log[0])
                await self._sleep(max(wait, 0.0))
                log.popleft()
            log.append(time.monotonic())

    async def _request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        throttle_key: str | None = None,
    ) -> Any:  # noqa: ANN401  # JSON payload shape depends on the endpoint
        full_path = f"{SNAPTRADE_API_PREFIX}{path}"
        attempt = 0
        while True:
            if throttle_key is not None:
                await self._throttle(throttle_key)
            params = {"clientId": self._client_id, "timestamp": str(int(time.time())), **(query or {})}
            query_string = urlencode(params)
            signature = build_signature(self._consumer_key, path=full_path, query=query_string, content=body)
            try:
                async with httpx.AsyncClient(transport=self._transport, timeout=SNAPTRADE_REQUEST_TIMEOUT_SECONDS) as http:
                    response = await http.request(
                        method,
                        f"{self._base_url}{full_path}?{query_string}",
                        json=body,
                        headers={"Signature": signature},
                    )
            except httpx.HTTPError as exc:
                if await self._backoff(attempt, None):
                    attempt += 1
                    continue
                raise UpstreamServiceUnavailableError("SnapTrade is unreachable or timed out.") from exc

            status = response.status_code
            if status < _HTTP_PAYMENT_REQUIRED - 1:
                return _json_or_none(response)
            if status == _HTTP_TOO_MANY_REQUESTS or status >= _HTTP_SERVER_ERROR:
                if await self._backoff(attempt, response):
                    attempt += 1
                    continue
                raise UpstreamServiceUnavailableError("SnapTrade is rate limiting or unavailable. Please retry later.")
            self._raise_for_client_error(response, full_path)

    async def _backoff(self, attempt: int, response: httpx.Response | None) -> bool:
        """Sleep before a retry; return ``False`` when retries or the wait budget are exhausted."""
        if attempt >= SNAPTRADE_MAX_RETRIES:
            return False
        delay = _reset_delay(response)
        if delay is None:
            delay = SNAPTRADE_BACKOFF_BASE_SECONDS * (2**attempt) + random.uniform(0, 1)  # noqa: S311  # jitter only
        if self._waited_total + delay > SNAPTRADE_MAX_TOTAL_WAIT_SECONDS:
            return False
        self._waited_total += delay
        await self._sleep(delay)
        return True

    def _raise_for_client_error(self, response: httpx.Response, path: str) -> None:
        status = response.status_code
        payload = _json_or_none(response)
        code = str(payload.get("code", "")) if isinstance(payload, dict) else ""
        if status == _HTTP_PAYMENT_REQUIRED and code in SNAPTRADE_REAUTH_CODES:
            raise BrokerReauthorizationRequiredError(
                "The SnapTrade brokerage connection is disabled or expired. Reconnect it and retry.",
                code=SNAPTRADE_AUTHORIZATION_EXPIRED_CODE,
            )
        if status == _HTTP_NOT_FOUND:
            raise _NotFoundError(path)
        if status in {_HTTP_UNAUTHORIZED, 403}:
            raise ConfigurationError("SnapTrade rejected the credentials. Check the Client ID and Consumer Key.")
        raise ConfigurationError(f"SnapTrade request failed with HTTP {status}.")


class _NotFoundError(ConfigurationError):
    """Raised for a 404 response; endpoints that expect it translate it."""


def _institution_name(authorization: dict[str, Any]) -> str | None:
    brokerage = authorization.get("brokerage")
    name = brokerage.get("name") if isinstance(brokerage, dict) else None
    return name if isinstance(name, str) and name else None


def _reset_delay(response: httpx.Response | None) -> float | None:
    if response is None or response.status_code != _HTTP_TOO_MANY_REQUESTS:
        return None
    for header in ("X-RateLimit-Account-Reset", "X-RateLimit-Reset"):
        raw = response.headers.get(header)
        if raw is None:
            continue
        try:
            return max(float(raw), 0.0)
        except ValueError:
            continue
    return None


def _json_or_none(response: httpx.Response) -> Any:  # noqa: ANN401  # arbitrary JSON
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        return None


def _as_list(data: object) -> list[dict[str, Any]]:
    if not isinstance(data, list):
        raise UpstreamServiceUnavailableError("SnapTrade returned an unexpected list payload.")
    return [item for item in data if isinstance(item, dict)]
