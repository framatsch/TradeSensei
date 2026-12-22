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

"""Credential-safe formatting for broker sync failure messages."""

import re
from collections.abc import Sequence

import httpx

from app.core.constants import (
    GENERIC_ID_STRATEGY_KEY,
    SCHEDULED_SYNC_ERROR_MAX_LENGTH,
    SCHWAB_TOKEN_SOURCE_KEY,
    SNAPTRADE_INSTITUTION_NAME_KEY,
)
from app.core.exceptions import (
    AccountNotFoundError,
    ConfigurationError,
    FlexAPIError,
    ImportAccountMismatchError,
    ImportNotAllowedError,
    ImportParseError,
    UnsupportedBrokerError,
)
from app.models.account import Account
from app.utils.encryption import decrypt_token

_NON_SECRET_PROPERTY_KEYS = frozenset({SCHWAB_TOKEN_SOURCE_KEY, GENERIC_ID_STRATEGY_KEY, SNAPTRADE_INSTITUTION_NAME_KEY})
_MIN_SECRET_LENGTH = 3
_QUERY_SECRET_RE = re.compile(
    r"([?&](?:t|token|key|api_key|secret|access_token|refresh_token)=)[^&\s]+",
    re.IGNORECASE,
)
_KNOWN_DOMAIN_SYNC_ERRORS = (
    ConfigurationError,
    FlexAPIError,
    ImportParseError,
    ImportAccountMismatchError,
    ImportNotAllowedError,
    UnsupportedBrokerError,
    AccountNotFoundError,
)
_LOGIN_REJECTED_STATUSES = frozenset({401, 403})
_TIMEOUT_MESSAGE = "Sync timed out after 10 minutes."
_GENERIC_FAILURE_MESSAGE = "Sync failed due to an unexpected error."


def collect_account_secrets(account: Account) -> list[str]:
    """Return decrypted non-blank credential values for redaction.

    Never raises on unreadable ciphertext and never logs secret values.
    """
    secrets: list[str] = []
    properties = getattr(account, "properties", None) or []
    for prop in properties:
        if prop.key in _NON_SECRET_PROPERTY_KEYS:
            continue
        try:
            value = decrypt_token(prop.value)
        except Exception:  # noqa: BLE001  # unreadable ciphertext cannot be redacted; never log it
            continue
        stripped = value.strip()
        if len(stripped) >= _MIN_SECRET_LENGTH:
            secrets.append(stripped)
    return secrets


def _redact(message: str, secrets: Sequence[str]) -> str:
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        message = message.replace(secret, "[REDACTED]")
    return _QUERY_SECRET_RE.sub(r"\1[REDACTED]", message)


def redact_exception(exc: Exception, secrets: Sequence[str]) -> None:
    """Remove credentials from the message of a domain exception, keeping its type and attributes."""
    if isinstance(exc, _KNOWN_DOMAIN_SYNC_ERRORS):
        original = str(exc)
        redacted = _redact(original, secrets)
        if redacted != original:
            exc.args = (redacted,)


def format_safe_sync_error(exc: BaseException, secrets: Sequence[str] = ()) -> str:
    """Return a bounded, credential-free error message safe to persist and display."""
    if isinstance(exc, TimeoutError):
        message = _TIMEOUT_MESSAGE
    elif isinstance(exc, _KNOWN_DOMAIN_SYNC_ERRORS):
        message = str(exc).strip() or _GENERIC_FAILURE_MESSAGE
    elif isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code
        message = (
            f"The broker rejected the login (HTTP {status_code}). Reconnect the account and sync again."
            if status_code in _LOGIN_REJECTED_STATUSES
            else f"The broker answered with HTTP {status_code}."
        )
    elif isinstance(exc, httpx.TransportError):
        message = "The broker could not be reached."
    else:
        message = _GENERIC_FAILURE_MESSAGE

    message = _redact(message, secrets)
    message = " ".join(message.split())
    if len(message) > SCHEDULED_SYNC_ERROR_MAX_LENGTH:
        message = message[: SCHEDULED_SYNC_ERROR_MAX_LENGTH - 3].rstrip() + "..."
    return message
