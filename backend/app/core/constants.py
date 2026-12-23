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

"""Application-wide constants.

All magic numbers and fixed limits live here so they can be referenced
by name everywhere else in the codebase.
"""

# ─── Pagination ───────────────────────────────────────────────────────────────

PAGINATION_DEFAULT_LIMIT: int = 20
"""Default number of items returned by list endpoints."""

PAGINATION_MAX_LIMIT: int = 100
"""Maximum number of items a caller may request in one page."""

PAGINATION_MIN_LIMIT: int = 1
"""Minimum number of items a caller may request in one page."""

# ─── Trade field sizes ────────────────────────────────────────────────────────

SYMBOL_MAX_LENGTH: int = 30
"""Maximum length for a trading symbol string (e.g. 'AAPL', 'ES').

Supports full OCC option symbol format (21 chars, e.g. 'CHTR  251003P00240000')
and other long instrument identifiers with headroom to spare.
"""

SYMBOL_MIN_LENGTH: int = 1
"""Minimum length for a trading symbol string."""

JOURNAL_MAX_LENGTH: int = 10_000
"""Maximum character length for free-text trade journal."""

NUMERIC_PRECISION: int = 18
"""Total digits for monetary / quantity NUMERIC columns."""

NUMERIC_SCALE: int = 8
"""Decimal places for monetary / quantity NUMERIC columns."""

# ─── Auth / JWT ───────────────────────────────────────────────────────────────

SECONDS_PER_DAY: int = 86_400
"""Number of seconds in one day."""

ACCESS_TOKEN_EXPIRE_MINUTES: int = int(__import__("os").environ.get("ACCESS_TOKEN_EXPIRE_MINUTES", "15"))
"""Lifetime of an access JWT in minutes.

Override via ACCESS_TOKEN_EXPIRE_MINUTES env var.
"""

REFRESH_TOKEN_EXPIRE_DAYS: int = 7
"""Lifetime of a refresh JWT in days."""

TOKEN_ALGORITHM: str = "HS256"
"""HMAC algorithm used when signing JWTs."""

ONE_TIME_TOKEN_EXPIRE_SECONDS: int = 60
"""Lifetime of a one-time OAuth exchange token in seconds."""

PASSWORD_RESET_TOKEN_EXPIRE_SECONDS: int = 3_600
"""Lifetime of a password-reset token in seconds (1 hour)."""

# ─── User field sizes ─────────────────────────────────────────────────────────

PASSWORD_MIN_LENGTH: int = 8
"""Minimum acceptable password length (characters)."""

USERNAME_MIN_LENGTH: int = 3
"""Minimum acceptable username length (characters)."""

USERNAME_MAX_LENGTH: int = 50
"""Maximum acceptable username length (characters)."""

DELETE_ACCOUNT_PASSWORD_MAX_LENGTH: int = 1024
"""Maximum accepted length of the password sent to confirm account deletion."""

STORAGE_USER_PREFIXES: tuple[str, ...] = ("daily-checkins/", "trades/", "playbooks/")
"""Object-storage key prefixes under which per-user files are stored (``<prefix><user_id>/``)."""

STORAGE_DELETE_BATCH_SIZE: int = 1000
"""Maximum number of keys accepted by one S3 ``delete_objects`` call."""

STORAGE_INTERNAL_CONNECT_TIMEOUT_SECONDS: int = 5
"""Connection timeout in seconds for backend-initiated S3 operations."""

STORAGE_INTERNAL_READ_TIMEOUT_SECONDS: int = 10
"""Read timeout in seconds for backend-initiated S3 operations."""

STORAGE_INTERNAL_MAX_ATTEMPTS: int = 1
"""Maximum total request attempts for backend-initiated S3 operations."""

# ─── Account field sizes ──────────────────────────────────────────────────────

ACCOUNT_NAME_MIN_LENGTH: int = 1
"""Minimum length for a broker-account name."""

ACCOUNT_NAME_MAX_LENGTH: int = 100
"""Maximum length for a broker-account name."""

CURRENCY_LENGTH: int = 3
"""Fixed length for ISO-4217 currency codes (e.g. 'USD', 'EUR')."""

ACCOUNT_NUMBER_MAX_LENGTH: int = 50
"""Maximum length for a broker account number string."""

ACCOUNT_PROPERTY_KEY_MAX_LENGTH: int = 50
"""Maximum length for an account property key (e.g. 'SCHWAB_APP_KEY')."""

ACCOUNT_PROPERTY_VALUE_MAX_LENGTH: int = 2000
"""Maximum length for an encrypted account property value."""

# ─── Metrics ──────────────────────────────────────────────────────────────────

METRICS_MIN_TRADES: int = 1
"""Minimum number of closed trades required to compute performance metrics."""

EQUITY_CURVE_MAX_POINTS: int = 1000
"""Maximum number of data points returned for the equity curve endpoint."""

# ─── Time-Series ──────────────────────────────────────────────────────────────

RETURN_DISTRIBUTION_DEFAULT_BUCKETS: int = 20
"""Default number of histogram buckets for the return distribution endpoint."""

RETURN_DISTRIBUTION_MIN_BUCKETS: int = 5
"""Minimum number of histogram buckets allowed for the return distribution endpoint."""

RETURN_DISTRIBUTION_MAX_BUCKETS: int = 100
"""Maximum number of histogram buckets allowed for the return distribution endpoint."""

ROLLING_WINRATE_MAX_POINTS: int = 2000
"""Maximum number of data points returned for the rolling win-rate endpoint."""

ROLLING_WINRATE_DEFAULT_WINDOW: int = 20
"""Default sliding window size (number of trades) for the rolling win-rate endpoint."""

ROLLING_WINRATE_MIN_WINDOW: int = 5
"""Minimum sliding window size for the rolling win-rate endpoint."""

ROLLING_WINRATE_MAX_WINDOW: int = 100
"""Maximum sliding window size for the rolling win-rate endpoint."""

# ─── Broker Import ────────────────────────────────────────────────────────────

BYTES_PER_MB: int = 1024 * 1024
"""Number of bytes in one mebibyte."""

IMPORT_MAX_FILE_SIZE_MB: int = 10
"""Maximum file size in megabytes allowed for broker import uploads."""

IMPORT_EXECUTIONS_BATCH_SIZE: int = 500
"""Default batch size for logical execution reads/updates during imports."""

IMPORT_RETRY_MAX_ATTEMPTS: int = 3
"""Maximum retry attempts for transient database errors in import hot paths."""

IMPORT_RETRY_BASE_DELAY_SECONDS: float = 0.05
"""Base delay in seconds for exponential backoff between import retries."""

IMPORT_MEMORY_ALERT_THRESHOLD_BYTES: int = 128 * BYTES_PER_MB
"""Peak-memory alert threshold (bytes) for import processing telemetry."""

IMPORT_SUPPORTED_FORMATS: list[str] = ["csv", "xlsx", "xml"]
"""File extensions accepted by the broker import endpoint."""

FLEX_BASE_URL: str = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService"
"""Base URL for the IBKR Flex Web Service API."""

FLEX_API_VERSION: str = "3"
"""IBKR Flex API version parameter value."""

FLEX_CONNECT_TIMEOUT_SECONDS: int = 10
"""Upper bound for establishing one connection to the Flex API."""

FLEX_CONNECT_MAX_ATTEMPTS: int = 3
"""Connection attempts per Flex HTTP request; only failed connection setups are repeated."""

FLEX_CONNECT_RETRY_DELAY_SECONDS: int = 1
"""Pause between two connection attempts."""

FLEX_POLL_INTERVAL_SECONDS: int = 10
"""Delay between polling attempts for Flex report generation (within IBKR's 10 req/min limit)."""

FLEX_POLL_MAX_ATTEMPTS: int = 6
"""Maximum number of polling attempts for Flex report readiness."""

FLEX_MIN_PERIOD_DAYS: int = 1
"""Minimum number of past days requested via the IBKR Flex ``p`` parameter."""

FLEX_MAX_PERIOD_DAYS: int = 365
"""Maximum number of past days requested via the IBKR Flex ``p`` parameter."""

FLEX_ERROR_CODE_RATE_LIMIT: str = "1018"
"""IBKR Flex error code indicating too many requests (rate limit)."""

FLEX_ERROR_CODE_IN_PROGRESS: str = "1019"
"""IBKR Flex error code indicating statement generation is still in progress."""

SCREENSHOT_MAX_FILE_SIZE_MB: int = 20
"""Maximum file size in megabytes allowed for screenshot uploads."""

# ─── Broker OAuth Property Keys ───────────────────────────────────────────────

SCHWAB_ACCESS_TOKEN: str = "SCHWAB_ACCESS_TOKEN"
"""AccountProperty key storing the encrypted Schwab OAuth access token."""

SCHWAB_REFRESH_TOKEN: str = "SCHWAB_REFRESH_TOKEN"
"""AccountProperty key storing the encrypted Schwab OAuth refresh token."""

SCHWAB_TOKEN_EXPIRES_AT: str = "SCHWAB_TOKEN_EXPIRES_AT"
"""AccountProperty key storing access-token expiry as an ISO-8601 UTC string."""

SCHWAB_OAUTH_CODE_VERIFIER: str = "SCHWAB_OAUTH_CODE_VERIFIER"
"""AccountProperty key storing the PKCE verifier for in-progress OAuth flows."""

SCHWAB_OAUTH_STATE: str = "SCHWAB_OAUTH_STATE"
"""AccountProperty key storing the CSRF state for in-progress OAuth flows."""

SCHWAB_OAUTH_STATE_ACCOUNT: str = "SCHWAB_OAUTH_STATE_ACCOUNT"
"""AccountProperty key storing encrypted state-to-account correlation payload."""

# ─── Schwab token source (optional external token service) ────────────────────

SCHWAB_TOKEN_SOURCE_KEY: str = "schwab_token_source"
"""AccountProperty key selecting the Schwab token source (``local`` or ``remote``)."""

SCHWAB_TOKEN_SERVICE_URL_KEY: str = "schwab_token_service_url"
"""AccountProperty key holding the base URL of the Schwab token service."""

SCHWAB_TOKEN_SERVICE_API_KEY_KEY: str = "schwab_token_service_api_key"  # noqa: S105  # property name, not a secret
"""AccountProperty key holding the API key for the Schwab token service."""

SCHWAB_TOKEN_SOURCE_LOCAL: str = "local"
"""Token source value: locally stored OAuth tokens (default)."""

SCHWAB_TOKEN_SOURCE_REMOTE_VALUE: str = "remote"
"""Token source value: access tokens come from the token service."""

SCHWAB_TOKEN_SOURCE_VALUES: frozenset[str] = frozenset({SCHWAB_TOKEN_SOURCE_LOCAL, SCHWAB_TOKEN_SOURCE_REMOTE_VALUE})
"""Accepted values of ``schwab_token_source``."""

SCHWAB_TOKEN_SOURCE_PROPERTY_KEYS: frozenset[str] = frozenset({SCHWAB_TOKEN_SOURCE_KEY, SCHWAB_TOKEN_SERVICE_URL_KEY, SCHWAB_TOKEN_SERVICE_API_KEY_KEY})
"""All property keys that belong to the token-source feature."""

SCHWAB_TOKEN_SOURCE_REMOTE: str = "SCHWAB_TOKEN_SOURCE_REMOTE"
"""Error code: local OAuth actions are not available for a remote-token-source account."""

SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED: str = "SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED"
"""Error code: the token service has no usable Schwab login and must be re-authorized there."""

SCHWAB_REQUEST_REJECTED: str = "SCHWAB_REQUEST_REJECTED"
"""Error code: Schwab refused a connection test made with the token-service access token (HTTP 401/403)."""

SCHWAB_TOKEN_SERVICE_MIN_LIFETIME_SECONDS: int = 300
"""Minimum remaining lifetime the token service guarantees for every access token."""

SCHWAB_TOKEN_SERVICE_CLUSTER_HOST_SUFFIXES: tuple[str, ...] = (".svc", ".svc.cluster.local")
"""Host suffixes for which plain ``http`` is accepted (cluster-internal)."""

# ─── Playbook field sizes ─────────────────────────────────────────────────────

PLAYBOOK_NAME_MIN_LENGTH: int = 1
"""Minimum length for a playbook name."""

PLAYBOOK_NAME_MAX_LENGTH: int = 100
"""Maximum length for a playbook name."""

# ─── Tag field sizes ──────────────────────────────────────────────────────────

TAG_NAME_MIN_LENGTH: int = 1
"""Minimum length for a tag name."""

TAG_NAME_MAX_LENGTH: int = 50
"""Maximum length for a tag name."""

# ─── Trade Note field sizes ───────────────────────────────────────────────────

NOTE_MAX_LENGTH: int = 5_000
"""Maximum character length for trade note content (enforced at API boundary)."""

EMOTION_MAX_LENGTH: int = 50
"""Maximum length for an emotion label attached to a trade note."""

# ─── MCP Attachment Guardrails ────────────────────────────────────────────────

MCP_ATTACHMENT_MAX_ITEMS: int = 4
"""Default maximum number of attachments returned per MCP attachment call."""

MCP_ATTACHMENT_MAX_INLINE_BYTES: int = 5 * 1024 * 1024
"""Maximum byte size for an image embedded inline as base64. Larger images
fall back to a presigned URL instead of base64 data."""

# ─── FX Rates ─────────────────────────────────────────────────────────────────

FX_RATE_SOURCE_ECB: str = "ecb"
"""Source identifier for ECB reference rates."""

FX_ECB_FALLBACK_DAYS: int = 3
"""Number of calendar days to look back when no rate exists for a given date
(accounts for weekends and public holidays)."""

FX_ECB_TIMEOUT_SECONDS: float = 5.0
"""HTTP timeout in seconds for ECB API calls."""

MILLISECONDS_PER_SECOND: int = 1000
"""Number of milliseconds in one second."""

# ─── Fresh-Start Import ───────────────────────────────────────────────────────

FRESH_START_STATEMENT_TIMEOUT_SECONDS: int = 60
"""Maximum wall-clock time (seconds) allowed for the fresh-start DB transaction.

Passed to PostgreSQL as ``SET LOCAL statement_timeout`` so that an
unexpectedly large account cannot hang the server indefinitely.  Configurable
via the ``FRESH_START_TIMEOUT`` environment variable (integer seconds)."""

# ─── Scheduled Broker Sync ────────────────────────────────────────────────────

SCHEDULED_SYNC_DEFAULT_TIME: str = "07:00"
"""Default local wall-clock time (HH:MM) for scheduled broker syncs."""

SCHEDULED_SYNC_DEFAULT_WEEKDAYS: tuple[int, ...] = (0, 1, 2, 3, 4)
"""Default scheduled weekdays (0=Monday through 4=Friday)."""

SCHEDULED_SYNC_DEFAULT_TIMEZONE: str = "UTC"
"""Default IANA time zone name for scheduled broker syncs."""

SCHEDULED_SYNC_DEFAULT_LOOKBACK_DAYS: int = 7
"""Default lookback window (days) for scheduled broker syncs."""

SCHEDULED_SYNC_MIN_LOOKBACK_DAYS: int = 1
"""Minimum configurable lookback window (days) for scheduled broker syncs."""

SCHEDULED_SYNC_MAX_LOOKBACK_DAYS: int = 30
"""Maximum configurable lookback window (days) for scheduled broker syncs."""

SCHEDULED_SYNC_MAX_CATCHUP_DAYS: int = 365
"""Maximum effective lookback (days) when catching up after an outage."""

SCHEDULED_SYNC_MISSED_WINDOW_MINUTES: int = 60
"""Maximum age (minutes) of a missed scheduled start that is still made up."""

SCHEDULED_SYNC_POLL_INTERVAL_SECONDS: int = 60
"""Interval (seconds) between scheduler due checks."""

SCHEDULED_SYNC_TIMEOUT_SECONDS: int = 600
"""Maximum wall-clock duration (seconds) for one broker sync run (10 minutes)."""

SCHEDULED_SYNC_STALE_RUNNING_MINUTES: int = 30
"""Age (minutes) after which a ``running`` row is reported as failed ("Interrupted")."""

SCHEDULED_SYNC_ERROR_MAX_LENGTH: int = 500
"""Maximum character length stored for a redacted sync error message."""

# ─── Execution-Overwrite Protection ────────────────────────────────────────────

PROTECTED_METADATA_COLUMNS: frozenset[str] = frozenset({"journal", "user_rating", "image_urls", "tradingview_link", "playbook_id"})
"""User-authored trade columns the FIFO aggregator never populates on
`TradeCreate`. Presence of any of these in a mutation's `model_fields_set`
signals user-authored metadata edit (marks the trade protected). The import
reconcile path must never write these columns — see
`ImportService.import_trades`'s reconcile-before-skip branch."""
PROTECTED_METADATA_UPDATE_FIELDS: frozenset[str] = PROTECTED_METADATA_COLUMNS | frozenset({"taxonomy_ids"})
"""Request fields on ``TradeUpdate`` that represent user-authored metadata edits
(including relation-backed ``taxonomy_ids``) and mark the trade protected."""
GENERIC_FORMAT = "tradesensei.executions"
GENERIC_VERSION = "1.0"
GENERIC_ERROR_LIMIT = 200
GENERIC_FUTURE_HOURS = 24
GENERIC_ID_MAX_LENGTH = 100
GENERIC_CONTRACT_MAX_LENGTH = 50
GENERIC_ID_STRATEGY_KEY = "generic_id_strategy"
SNAPTRADE_CLIENT_ID_KEY = "snaptrade_client_id"
SNAPTRADE_CONSUMER_KEY_KEY = "snaptrade_consumer_key"  # noqa: S105  # property name, not a secret
SNAPTRADE_ACCOUNT_ID_KEY = "snaptrade_account_id"
SNAPTRADE_AUTHORIZATION_ID_KEY = "snaptrade_authorization_id"
SNAPTRADE_INSTITUTION_NAME_KEY = "snaptrade_institution_name"
SNAPTRADE_BOUND_ACCOUNT_ID_KEY = "snaptrade_bound_account_id"
# Property keys the credentials endpoint never returns; only their presence is reported.
WRITE_ONLY_PROPERTY_KEYS = frozenset({SNAPTRADE_CONSUMER_KEY_KEY})
# Internal/link properties written only by the link service; rejected in generic create/PATCH.
SNAPTRADE_LINK_PROPERTY_KEYS = frozenset(
    {
        SNAPTRADE_ACCOUNT_ID_KEY,
        SNAPTRADE_AUTHORIZATION_ID_KEY,
        SNAPTRADE_INSTITUTION_NAME_KEY,
        SNAPTRADE_BOUND_ACCOUNT_ID_KEY,
    }
)
# Properties omitted from the credentials read (system-owned or link metadata).
HIDDEN_CREDENTIAL_PROPERTY_KEYS = frozenset({GENERIC_ID_STRATEGY_KEY}) | SNAPTRADE_LINK_PROPERTY_KEYS
IMPORT_BYTES_PER_MB = 1024 * 1024
GENERIC_SCHEMA_PREFIX = "/imports/formats/generic"
AUDIT_SUCCESS_STATUS = 200
