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

"""Client and in-memory token cache for an optional, external Schwab token service.

The token service holds the single Schwab OAuth login and hands out short-lived
access tokens. This module implements the client side of its HTTP contract:

* ``GET  /v1/schwab/apps/{app_id}/access-token``
* ``POST /v1/schwab/apps/{app_id}/access-token/refresh`` with the JSON body
  ``{"rejected_expires_at": "<expires_at of the token Schwab rejected>"}``
* ``GET  /v1/schwab/apps/{app_id}/status``

All requests carry ``Authorization: Bearer <service API key>``. Errors use Problem
Details (``application/problem+json``) with a ``code`` and are mapped to the typed
exceptions below. Response bodies are never copied into messages.

Secrets: the API key is only ever put into the ``Authorization`` request header. It
never appears in exceptions, ``repr`` output or log records, and the original
``httpx`` exceptions (which carry the request and its headers) are not chained into
the raised errors. Access tokens are excluded from ``repr``.
"""

import asyncio
import hashlib
import ipaddress
import logging
import math
import re
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

from app.core.config import settings
from app.core.constants import SCHWAB_TOKEN_SERVICE_CLUSTER_HOST_SUFFIXES, SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED
from app.core.exceptions import BrokerReauthorizationRequiredError, ConfigurationError, UpstreamServiceUnavailableError

logger = logging.getLogger(__name__)

_REDACTED = "[REDACTED]"
_SENSITIVE_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie"})
_HTTP_UNAUTHORIZED = 401
_HTTP_FORBIDDEN = 403
_HTTP_TOO_MANY_REQUESTS = 429
_HTTP_SERVER_ERROR = 500
_HTTP_UNPROCESSABLE = 422
_HTTP_SUCCESS_MIN = 200
_HTTP_SUCCESS_MAX = 300
_HTTP_SERVICE_UNAVAILABLE = 503

MAX_RESPONSE_BYTES = 64 * 1024
"""Upper bound for a token-service response body; larger bodies are treated as a failure."""
FAILURE_BACKOFF_SECONDS = 10.0
"""After a failed fetch without a usable cached token, callers get the same failure for this long."""
MAX_RETRY_AFTER_SECONDS = 3600.0
"""Upper bound applied to a ``Retry-After`` value from the token service."""
DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS = 30.0
"""Cooldown for forced refreshes when a 429 carries no ``Retry-After``."""
MAX_CACHE_ENTRIES = 256
"""Upper bound for cached tokens, remembered failures and cooldowns."""
_HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
_FORBIDDEN_URL_CHARS_RE = re.compile(r"[\x00-\x20\x7f-\x9f\\]")
_APP_PATH_RE = re.compile(r"^(?P<base>.*?)/v1/schwab/apps/(?P<app_id>[a-z0-9][a-z0-9-]{0,62})$")
_SERVICE_PATH_RE = re.compile(r"/v1/schwab(?:/|$)")

TOKEN_SERVICE_TRANSPORT: httpx.AsyncBaseTransport | None = None
"""Optional ``httpx`` transport used for every token-service request. Test seam only."""


def validate_token_service_url(url: str) -> str:
    """Validate and normalise the token-service URL entered by the user.

    Two forms are accepted: the complete client URL copied from the token service,
    ``<base>/v1/schwab/apps/<app_id>`` (``app_id`` matching
    ``[a-z0-9][a-z0-9-]{0,62}``), or the plain service base URL (legacy; the app
    identifier then comes from the ``schwab_token_service_app_id`` setting). Any other
    path containing ``/v1/schwab`` (e.g. one ending in ``/access-token``) is rejected.

    The URL must use ``https``; plain ``http`` is accepted only for
    cluster-internal hosts (``.svc`` / ``.svc.cluster.local``). User information,
    query and fragment are rejected. A trailing slash is removed.

    Args:
        url: URL entered by the user.

    Returns:
        The URL without a trailing slash (including the app path, if given).

    Raises:
        ValueError: If any rule is violated. The message never contains the URL.
    """
    candidate = url.strip()
    if _FORBIDDEN_URL_CHARS_RE.search(candidate):
        raise ValueError("schwab_token_service_url must not contain whitespace, control characters or backslashes")
    try:
        parts = urlsplit(candidate)
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise ValueError("schwab_token_service_url is not a valid URL") from exc
    if parts.scheme not in {"http", "https"} or not hostname:
        raise ValueError("schwab_token_service_url must be an absolute http(s) URL")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("schwab_token_service_url must not contain credentials")
    if parts.query or parts.fragment or "?" in candidate or "#" in candidate:
        raise ValueError("schwab_token_service_url must not contain a query or fragment")
    if not _is_valid_host(hostname):
        raise ValueError("schwab_token_service_url has an invalid host")
    if parts.scheme == "http" and not hostname.lower().endswith(SCHWAB_TOKEN_SERVICE_CLUSTER_HOST_SUFFIXES):
        raise ValueError("schwab_token_service_url must use https (http is only allowed for cluster-internal hosts)")
    path = parts.path.rstrip("/")
    if _SERVICE_PATH_RE.search(path) and not _APP_PATH_RE.fullmatch(path):
        raise ValueError(
            "schwab_token_service_url must be the client URL from the token service (<base>/v1/schwab/apps/<app_id>, "
            "app_id in lowercase letters, digits and hyphens) or the plain service base URL"
        )
    host = f"[{hostname}]" if ":" in hostname else hostname
    netloc = host if port is None else f"{host}:{port}"
    return urlunsplit((parts.scheme, netloc, path, "", ""))


def split_token_service_url(url: str) -> tuple[str, str | None]:
    """Validate the URL and split it into the service base URL and the app identifier.

    Args:
        url: Either the complete client URL ``<base>/v1/schwab/apps/<app_id>`` or the plain base URL.

    Returns:
        ``(base_url, app_id)``; ``app_id`` is ``None`` when the URL carries no app path.

    Raises:
        ValueError: If :func:`validate_token_service_url` rejects the URL.
    """
    normalised = validate_token_service_url(url)
    parts = urlsplit(normalised)
    match = _APP_PATH_RE.fullmatch(parts.path)
    if match is None:
        return normalised, None
    return urlunsplit((parts.scheme, parts.netloc, match["base"], "", "")), match["app_id"]


def resolve_token_service_url(url: str) -> tuple[str, str]:
    """Return ``(base_url, effective app_id)``: the app id from the URL wins over the setting.

    Raises:
        ValueError: If the URL is rejected or no app identifier results.
    """
    base_url, url_app_id = split_token_service_url(url)
    app_id = (url_app_id or settings.schwab_token_service_app_id).strip()
    if not app_id:
        raise ValueError("app_id must not be empty")
    return base_url, app_id


def _is_valid_host(hostname: str) -> bool:
    """Accept DNS names and IP literals only (no ``%``, no scope ids, no odd characters)."""
    if "%" in hostname:
        return False
    if ":" in hostname:
        try:
            ipaddress.IPv6Address(hostname)
        except ValueError:
            return False
        return True
    return _HOSTNAME_RE.fullmatch(hostname) is not None


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class _ResponseTooLarge(Exception):
    """Internal marker: the response body exceeded ``MAX_RESPONSE_BYTES``."""


class TokenServiceError(Exception):
    """Base class of every error raised by the token-service client.

    Attributes:
        message: Fixed, secret-free message.
        status_code: HTTP status, ``None`` for transport errors.
        code: Problem Details ``code`` when present.
    """

    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None) -> None:
        """Store the message, HTTP status and Problem Details code."""
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class InvalidServiceKey(TokenServiceError):
    """401 ``INVALID_SERVICE_KEY``: the API key is unknown. Do not retry."""


class ServiceKeyDisabled(InvalidServiceKey):
    """403 ``SERVICE_KEY_DISABLED``: the API key was revoked. Do not retry."""


class AppNotAllowed(TokenServiceError):
    """403 ``APP_NOT_ALLOWED``: the key is not bound to the requested app identifier.

    Attributes:
        app_id: The app identifier that was requested.
    """

    def __init__(self, message: str, *, app_id: str, status_code: int | None = None, code: str | None = None) -> None:
        """Store the requested app identifier."""
        super().__init__(message, status_code=status_code, code=code)
        self.app_id = app_id


class ReauthRequired(TokenServiceError):
    """503 ``REAUTH_REQUIRED``: a human must log in again at the token service."""


class TokenServiceUnavailable(TokenServiceError):
    """The service could not deliver a token right now (timeout, connection, 5xx, 503 ``UPSTREAM_UNAVAILABLE``)."""


class InvalidTokenServiceResponse(TokenServiceUnavailable):
    """The service answered 2xx, but the body does not match the contract."""


class RequestRejected(TokenServiceError):
    """422 ``VALIDATION_ERROR``: the service refused the request itself. A retry cannot help."""


class UnexpectedAnswer(TokenServiceError):
    """Any other 3xx/4xx answer (for example 404 from a wrong base path). A retry cannot help."""


class RefreshRateLimited(TokenServiceError):
    """429 ``REFRESH_RATE_LIMITED``: forced refresh was called too often.

    Attributes:
        retry_after: ``Retry-After`` in seconds, if sent.
    """

    def __init__(self, message: str, *, retry_after: float | None, status_code: int | None = None, code: str | None = None) -> None:
        """Store the ``Retry-After`` value."""
        super().__init__(message, status_code=status_code, code=code)
        self.retry_after = retry_after


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AccessToken:
    """Access token as returned by the service; ``access_token`` is hidden in ``repr``.

    Attributes:
        access_token: The opaque bearer token.
        expires_at: Expiry of the access token (UTC).
        app_key: Schwab app key reported by the service.
        token_type: Token type, normally ``Bearer``.
        refresh_token_expires_at: Expiry of the refresh token at the service, if known.
        expires_at_raw: ``expires_at`` exactly as sent, echoed as ``rejected_expires_at``.
    """

    access_token: str = field(repr=False)
    expires_at: datetime
    app_key: str = ""
    token_type: str = "Bearer"  # noqa: S105  # token type label, not a secret
    refresh_token_expires_at: datetime | None = None
    expires_at_raw: str = ""

    def seconds_remaining(self, now: datetime | None = None) -> float:
        """Seconds until ``expires_at`` (negative once expired)."""
        return (self.expires_at - (now or datetime.now(UTC))).total_seconds()


@dataclass(frozen=True)
class ServiceStatus:
    """Connection state of one app at the service (no token values).

    Attributes:
        state: ``connected``, ``reauth_required`` or ``not_configured``.
        expires_at: Expiry of the current access token, if known.
        refresh_token_expires_at: Expiry of the refresh token, if known.
        last_refresh_at: Time of the last refresh, if known.
    """

    state: str
    expires_at: datetime | None = None
    refresh_token_expires_at: datetime | None = None
    last_refresh_at: datetime | None = None


def redact_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of ``headers`` with credential-bearing values replaced."""
    return {name: (_REDACTED if name.lower() in _SENSITIVE_HEADERS else value) for name, value in headers.items()}


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class SchwabTokenServiceClient:
    """Client of the token service for one Schwab app.

    The URL is validated with :func:`validate_token_service_url` on every
    construction, so the URL rule is re-checked before any request is sent.

    Args:
        base_url: The client URL from the token service, e.g.
            ``https://tokens.example.com/v1/schwab/apps/default``, or the plain service
            base URL, e.g. ``https://tokens.example.com``.
        api_key: The service API key (sent as a Bearer token).
        app_id: Schwab app identifier at the service, used when the URL carries none.
            Defaults to the setting. An app identifier in the URL always wins.
        timeout: Per-request timeout in seconds. Defaults to the setting.
        transport: Optional ``httpx`` transport, mainly for tests.

    Raises:
        ValueError: If the URL violates the safeguard or a value is empty.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        app_id: str | None = None,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Validate the arguments and create the HTTP client."""
        if not api_key.strip():
            raise ValueError("api_key must not be empty")
        service_base_url, url_app_id = split_token_service_url(base_url)
        resolved_app_id = (url_app_id or (app_id if app_id is not None else settings.schwab_token_service_app_id)).strip()
        if not resolved_app_id:
            raise ValueError("app_id must not be empty")
        self._base_url = service_base_url
        self._api_key = api_key.strip()
        self._app_id = resolved_app_id
        self._timeout = timeout if timeout is not None else settings.schwab_token_service_timeout_seconds
        # No redirects: a redirect must never carry the Authorization header elsewhere.
        self._http = httpx.AsyncClient(timeout=self._timeout, follow_redirects=False, transport=transport or TOKEN_SERVICE_TRANSPORT)

    def __repr__(self) -> str:
        """Return a representation without the API key."""
        return f"SchwabTokenServiceClient(base_url={self._base_url!r}, app_id={self._app_id!r}, api_key={_REDACTED!r})"

    @property
    def app_id(self) -> str:
        """The app identifier used in the request paths."""
        return self._app_id

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._http.aclose()

    async def __aenter__(self) -> "SchwabTokenServiceClient":
        """Enter the async context."""
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        """Close the client on exit."""
        await self.aclose()

    async def fetch_access_token(self) -> AccessToken:
        """Return the app's current access token (the service refreshes it if needed)."""
        response = await self._request("GET", "access-token")
        return self._parse_token(response)

    async def force_refresh(self, rejected_expires_at: "AccessToken | datetime | str") -> AccessToken:
        """Ask for a new token after Schwab rejected the one expiring at ``rejected_expires_at``.

        The service is idempotent per rejected token: if it already holds a later
        token it returns that one without calling Schwab.
        """
        body = {"rejected_expires_at": _format_rejected(rejected_expires_at)}
        response = await self._request("POST", "access-token/refresh", json=body)
        return self._parse_token(response)

    async def status(self) -> ServiceStatus:
        """Return the connection state of the app (no token values)."""
        response = await self._request("GET", "status")
        data = self._json_object(response)
        state = data.get("state")
        if not isinstance(state, str) or not state:
            raise InvalidTokenServiceResponse("Token service status response has no state", status_code=response.status_code)
        return ServiceStatus(
            state=state,
            expires_at=_optional_datetime(data.get("expires_at")),
            refresh_token_expires_at=_optional_datetime(data.get("refresh_token_expires_at")),
            last_refresh_at=_optional_datetime(data.get("last_refresh_at")),
        )

    def _url(self, suffix: str) -> str:
        return f"{self._base_url}/v1/schwab/apps/{quote(self._app_id, safe='')}/{suffix}"

    async def _request(self, method: str, suffix: str, *, json: dict[str, Any] | None = None) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        try:
            # One overall deadline for connect, send and the full body, not only per phase.
            async with asyncio.timeout(self._timeout):
                request = self._http.build_request(method, self._url(suffix), headers=headers, json=json)
                response = await self._read_limited(await self._http.send(request, stream=True))
        except (TimeoutError, httpx.TimeoutException):
            logger.warning("Token service request timed out", extra={"path": suffix})
            raise TokenServiceUnavailable(f"Token service did not answer within {self._timeout:g}s") from None
        except _ResponseTooLarge:
            logger.warning("Token service response too large", extra={"path": suffix})
            raise InvalidTokenServiceResponse("Token service response is too large") from None
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            # Only the exception class is reported: httpx errors reference the request and its headers.
            logger.warning("Token service request failed", extra={"path": suffix, "error_type": type(exc).__name__})
            raise TokenServiceUnavailable(f"Token service request failed ({type(exc).__name__})") from None
        if _HTTP_SUCCESS_MIN <= response.status_code < _HTTP_SUCCESS_MAX:
            return response
        raise self._error_for(response)

    @staticmethod
    async def _read_limited(response: httpx.Response) -> httpx.Response:
        """Read the body of a streamed response, refusing more than ``MAX_RESPONSE_BYTES``."""
        try:
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise _ResponseTooLarge
                chunks.append(chunk)
        finally:
            await response.aclose()
        headers = [(k, v) for k, v in response.headers.multi_items() if k.lower() not in {"content-encoding", "content-length", "transfer-encoding"}]
        return httpx.Response(response.status_code, headers=headers, content=b"".join(chunks), request=response.request)

    def _error_for(self, response: httpx.Response) -> TokenServiceError:
        status = response.status_code
        code = _problem_code(response)
        common: dict[str, Any] = {"status_code": status, "code": code}
        if status == _HTTP_UNAUTHORIZED:
            return InvalidServiceKey("Token service rejected the API key", **common)
        if status == _HTTP_FORBIDDEN and code == "SERVICE_KEY_DISABLED":
            return ServiceKeyDisabled("Token service API key is disabled", **common)
        if status == _HTTP_FORBIDDEN:
            return AppNotAllowed(f"Token service API key is not allowed to use app '{self._app_id}'", app_id=self._app_id, **common)
        if status == _HTTP_TOO_MANY_REQUESTS:
            return RefreshRateLimited("Token service rate-limited the refresh", retry_after=_retry_after(response), **common)
        if status == _HTTP_SERVICE_UNAVAILABLE and code == "REAUTH_REQUIRED":
            return ReauthRequired("Schwab re-authorization required at the token service", **common)
        if status >= _HTTP_SERVER_ERROR:
            return TokenServiceUnavailable(f"Token service unavailable (HTTP {status})", **common)
        if status == _HTTP_UNPROCESSABLE:
            return RequestRejected("Token service rejected the request (HTTP 422)", **common)
        return UnexpectedAnswer(f"Token service answered unexpectedly (HTTP {status})", **common)

    @staticmethod
    def _json_object(response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise InvalidTokenServiceResponse("Token service response is not a JSON object", status_code=response.status_code)
        return data

    def _parse_token(self, response: httpx.Response) -> AccessToken:
        data = self._json_object(response)
        access_token = data.get("access_token")
        app_key = data.get("app_key")
        raw_expires = data.get("expires_at")
        if not isinstance(access_token, str) or not access_token:
            raise InvalidTokenServiceResponse("Token service response has no access_token", status_code=response.status_code)
        expires_at = _optional_datetime(raw_expires)
        if expires_at is None or not isinstance(raw_expires, str):
            raise InvalidTokenServiceResponse("Token service response has no valid expires_at", status_code=response.status_code)
        token_type = data.get("token_type")
        return AccessToken(
            access_token=access_token,
            expires_at=expires_at,
            expires_at_raw=raw_expires,
            app_key=app_key if isinstance(app_key, str) else "",
            token_type=token_type if isinstance(token_type, str) else "Bearer",
            refresh_token_expires_at=_optional_datetime(data.get("refresh_token_expires_at")),
        )


def _optional_datetime(value: Any) -> datetime | None:  # noqa: ANN401  # parses untyped JSON values
    """Parse an ISO-8601 timestamp (``Z`` allowed) as an aware datetime, else ``None``."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _format_rejected(value: "AccessToken | datetime | str") -> str:
    if isinstance(value, AccessToken):
        return value.expires_at_raw or _format_datetime(value.expires_at)
    if isinstance(value, datetime):
        return _format_datetime(value)
    return value


def _format_datetime(value: datetime) -> str:
    aware = value if value.tzinfo else value.replace(tzinfo=UTC)
    return aware.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _problem_code(response: httpx.Response) -> str | None:
    """Return the Problem Details ``code`` of a response, if any."""
    try:
        data = response.json()
    except ValueError:
        return None
    code = data.get("code") if isinstance(data, dict) else None
    return code if isinstance(code, str) else None


def _retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    return min(max(0.0, value), MAX_RETRY_AFTER_SECONDS)


# ---------------------------------------------------------------------------
# Domain error mapping
# ---------------------------------------------------------------------------


def to_domain_error(exc: TokenServiceError) -> ConfigurationError:
    """Map a token-service error onto the existing broker exceptions.

    * ``REAUTH_REQUIRED`` -> :class:`BrokerReauthorizationRequiredError` (HTTP 409)
    * rejected key or app, a refused request (422) and unexpected 3xx/4xx answers ->
      :class:`ConfigurationError` (HTTP 400)
    * everything transient (timeouts, 5xx incl. ``UPSTREAM_UNAVAILABLE`` and
      ``ENCRYPTION_UNAVAILABLE``) and rate limits -> :class:`UpstreamServiceUnavailableError` (HTTP 503)

    The messages are fixed texts; they never contain the API key, a token or a response body.
    """
    if isinstance(exc, ReauthRequired):
        return BrokerReauthorizationRequiredError(
            "Schwab authorization has expired at the token service. Re-authorize at the token service, then retry.",
            code=SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED,
        )
    if isinstance(exc, ServiceKeyDisabled):
        return ConfigurationError("The token-service API key is disabled.")
    if isinstance(exc, InvalidServiceKey):
        return ConfigurationError("The token-service API key was rejected.")
    if isinstance(exc, AppNotAllowed):
        return ConfigurationError(f"The token-service API key is not allowed to use the app '{exc.app_id}'.")
    if isinstance(exc, RefreshRateLimited):
        retry_after = math.ceil(exc.retry_after) if exc.retry_after is not None else None
        suffix = f" Try again in {retry_after} seconds." if retry_after is not None else " Try again later."
        return UpstreamServiceUnavailableError(f"The token service rate-limited the token refresh.{suffix}", retry_after=retry_after)
    if isinstance(exc, RequestRejected):
        return ConfigurationError("The token service rejected the request. Check the token-service URL and its app identifier.")
    if isinstance(exc, UnexpectedAnswer):
        return ConfigurationError(f"The token service answered unexpectedly (HTTP {exc.status_code}). Check the token-service URL.")
    return UpstreamServiceUnavailableError("The token service is unavailable. Try again later.")


# ---------------------------------------------------------------------------
# In-memory token cache (process-local, never persisted)
# ---------------------------------------------------------------------------

CacheKey = tuple[str, str, str]
_TOKEN_CACHE: dict[CacheKey, AccessToken] = {}
_FAILURES: dict[CacheKey, tuple[float, TokenServiceError]] = {}
_COOLDOWNS: dict[CacheKey, float] = {}


class _LockEntry:
    """A per-key lock together with the number of tasks that currently hold or await it."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.users = 0


_KEY_LOCKS: dict[CacheKey, _LockEntry] = {}


def cache_key(base_url: str, api_key: str) -> CacheKey:
    """Return the cache key: service base URL, effective app identifier and SHA-256 digest of the API key.

    Raises:
        ValueError: If the URL is rejected by :func:`validate_token_service_url`.
    """
    service_base_url, app_id = resolve_token_service_url(base_url)
    return (service_base_url, app_id, hashlib.sha256(api_key.strip().encode("utf-8")).hexdigest())


def _cache_key(base_url: str, api_key: str) -> CacheKey:
    try:
        return cache_key(base_url, api_key)
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc


def clear_token_cache() -> None:
    """Drop every cached token, failure, cooldown and lock (used by tests)."""
    _TOKEN_CACHE.clear()
    _FAILURES.clear()
    _COOLDOWNS.clear()
    _KEY_LOCKS.clear()


def _usable(token: AccessToken, margin: float) -> bool:
    return token.seconds_remaining() > margin


def _prune() -> None:
    """Drop expired tokens, elapsed failures and cooldowns, and cap every table at ``MAX_CACHE_ENTRIES``."""
    now = time.monotonic()
    for key in [k for k, token in _TOKEN_CACHE.items() if token.seconds_remaining() <= 0]:
        del _TOKEN_CACHE[key]
    for key in [k for k, (until, _) in _FAILURES.items() if until <= now]:
        del _FAILURES[key]
    for key in [k for k, until in _COOLDOWNS.items() if until <= now]:
        del _COOLDOWNS[key]
    for table in (_TOKEN_CACHE, _FAILURES, _COOLDOWNS):
        while len(table) > MAX_CACHE_ENTRIES:
            del table[next(iter(table))]


@asynccontextmanager
async def _key_lock(key: CacheKey) -> AsyncIterator[None]:
    """Serialise work per key; the lock entry is removed again when nobody uses it."""
    entry = _KEY_LOCKS.get(key)
    if entry is None:
        entry = _KEY_LOCKS[key] = _LockEntry()
    entry.users += 1
    try:
        async with entry.lock:
            yield
    finally:
        entry.users -= 1
        if entry.users == 0 and _KEY_LOCKS.get(key) is entry:
            del _KEY_LOCKS[key]


def _build_client(base_url: str, api_key: str) -> SchwabTokenServiceClient:
    try:
        return SchwabTokenServiceClient(base_url, api_key)
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc


def _discard_on_rejection(key: CacheKey, exc: TokenServiceError) -> None:
    """Drop the cached token after a key or app rejection and log it at error level."""
    if isinstance(exc, InvalidServiceKey | AppNotAllowed):
        _TOKEN_CACHE.pop(key, None)
        logger.error("Token service rejected the configured API key or app (%s)", exc.code or type(exc).__name__)
    elif isinstance(exc, RequestRejected | UnexpectedAnswer):
        logger.error("Token service refused the request (HTTP %s, %s)", exc.status_code, exc.code or "no code")


def _remember_failure(key: CacheKey, exc: TokenServiceError) -> None:
    """Remember a transient failure so concurrent and immediately following callers do not hit the service again."""
    if isinstance(exc, TokenServiceUnavailable):
        _FAILURES[key] = (time.monotonic() + FAILURE_BACKOFF_SECONDS, exc)


async def get_access_token(base_url: str, api_key: str) -> AccessToken:
    """Return a token for the service, from the cache while it is still fresh.

    A cached token is reused while more than ``schwab_token_refresh_margin_seconds``
    remain. Concurrent callers for the same key share one fetch. If a renewal fails
    transiently and the cached token has not yet expired, that token is used. Without a
    usable token, a transient failure is remembered for ``FAILURE_BACKOFF_SECONDS`` and
    every caller in that window gets the same failure without another request.

    Raises:
        ConfigurationError: If the URL is not allowed or the key or app is rejected.
        BrokerReauthorizationRequiredError: If the service needs a new login.
        UpstreamServiceUnavailableError: If the service is unavailable and no usable token is cached.
    """
    key = _cache_key(base_url, api_key)
    margin = settings.schwab_token_refresh_margin_seconds
    _prune()
    cached = _TOKEN_CACHE.get(key)
    if cached is not None and _usable(cached, margin):
        return cached
    client = _build_client(base_url, api_key)
    try:
        async with _key_lock(key):
            _prune()
            cached = _TOKEN_CACHE.get(key)
            if cached is not None and _usable(cached, margin):
                return cached
            failure = _FAILURES.get(key)
            if failure is not None:
                if cached is not None and cached.seconds_remaining() > 0:
                    return cached
                raise to_domain_error(failure[1]) from None
            try:
                token = await client.fetch_access_token()
            except TokenServiceError as exc:
                _discard_on_rejection(key, exc)
                _remember_failure(key, exc)
                if isinstance(exc, TokenServiceUnavailable) and cached is not None and cached.seconds_remaining() > 0:
                    logger.warning("Token service unavailable; using the cached token")
                    return cached
                raise to_domain_error(exc) from None
            _TOKEN_CACHE[key] = token
            _FAILURES.pop(key, None)
            _prune()
            return token
    finally:
        await client.aclose()


async def force_refresh_access_token(base_url: str, api_key: str, rejected: AccessToken) -> AccessToken:
    """Ask the service for a new token after Schwab rejected ``rejected`` and cache the answer.

    If the cache already holds a token that expires later than ``rejected``, that token is
    returned without a request. After a 429, no further forced refresh is sent for this key
    until the ``Retry-After`` time has passed.

    Raises:
        ConfigurationError: If the URL is not allowed or the key or app is rejected.
        BrokerReauthorizationRequiredError: If the service needs a new login.
        UpstreamServiceUnavailableError: On rate limiting or when the service is unavailable.
    """
    key = _cache_key(base_url, api_key)
    client = _build_client(base_url, api_key)
    try:
        async with _key_lock(key):
            _prune()
            newer = _TOKEN_CACHE.get(key)
            if newer is not None and newer.expires_at > rejected.expires_at and newer.seconds_remaining() > 0:
                return newer
            cooldown_until = _COOLDOWNS.get(key)
            if cooldown_until is not None and cooldown_until > time.monotonic():
                remaining = max(1, math.ceil(cooldown_until - time.monotonic()))
                raise UpstreamServiceUnavailableError(
                    f"The token service rate-limited the token refresh. Try again in {remaining} seconds.", retry_after=remaining
                )
            try:
                token = await client.force_refresh(rejected)
            except TokenServiceError as exc:
                _discard_on_rejection(key, exc)
                if isinstance(exc, RefreshRateLimited):
                    wait = exc.retry_after if exc.retry_after is not None else DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS
                    _COOLDOWNS[key] = time.monotonic() + wait
                raise to_domain_error(exc) from None
            _TOKEN_CACHE[key] = token
            _COOLDOWNS.pop(key, None)
            _prune()
            return token
    finally:
        await client.aclose()


async def get_service_status(base_url: str, api_key: str) -> ServiceStatus:
    """Return the app status at the token service (never cached).

    Raises:
        ConfigurationError: If the URL is not allowed.
        TokenServiceError: For every failure of the request, so the caller can classify it.
    """
    client = _build_client(base_url, api_key)
    try:
        return await client.status()
    finally:
        await client.aclose()
