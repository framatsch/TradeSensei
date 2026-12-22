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

from app.core.constants import (
    GENERIC_ID_STRATEGY_KEY,
    SCHEDULED_SYNC_ERROR_MAX_LENGTH,
    SCHWAB_TOKEN_SOURCE_KEY,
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

_NON_SECRET_PROPERTY_KEYS = frozenset({SCHWAB_TOKEN_SOURCE_KEY, GENERIC_ID_STRATEGY_KEY})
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


def format_safe_sync_error(exc: BaseException, secrets: Sequence[str] = ()) -> str:
    """Return a bounded, credential-free error message safe to persist and display."""
    if isinstance(exc, TimeoutError):
        message = _TIMEOUT_MESSAGE
    elif isinstance(exc, _KNOWN_DOMAIN_SYNC_ERRORS):
        message = str(exc).strip() or _GENERIC_FAILURE_MESSAGE
    else:
        message = _GENERIC_FAILURE_MESSAGE

    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        message = message.replace(secret, "[REDACTED]")
    message = _QUERY_SECRET_RE.sub(r"\1[REDACTED]", message)
    message = " ".join(message.split())
    if len(message) > SCHEDULED_SYNC_ERROR_MAX_LENGTH:
        message = message[: SCHEDULED_SYNC_ERROR_MAX_LENGTH - 3].rstrip() + "..."
    return message
