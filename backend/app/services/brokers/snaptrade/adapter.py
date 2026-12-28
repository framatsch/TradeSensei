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


"""SnapTrade adapter: JSON import, 1:1 account binding, Personal-key sync."""

import json
import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app.core.exceptions import (
    BrokerReauthorizationRequiredError,
    ConfigurationError,
    ImportAccountMismatchError,
    UpstreamServiceUnavailableError,
)
from app.models.account import Account, AccountType
from app.repositories.account_repository import AccountRepository
from app.services.brokers.contracts import (
    BrokerAdapter,
    BrokerType,
    CanonicalImportBatch,
    FetchedPayload,
    ImportPolicy,
    SyncWindow,
)
from app.services.brokers.credentials import resolve_optional_property, resolve_property
from app.services.brokers.snaptrade.keys import (
    SNAPTRADE_ACCOUNT_ID_KEY,
    SNAPTRADE_AUTHORIZATION_EXPIRED_CODE,
    SNAPTRADE_AUTHORIZATION_ID_KEY,
    SNAPTRADE_CLIENT_ID_KEY,
    SNAPTRADE_CONSUMER_KEY_KEY,
)
from app.utils.parsers.snaptrade_json import SNAPTRADE_ENVELOPE_FORMAT, SnapTradeJSONParser, decode_snaptrade_payload
from app.utils.snaptrade_client import (
    SNAPTRADE_ORDERS_LOOKBACK_DAYS,
    SnapTradeAuthorizationNotFoundError,
    SnapTradeClient,
)

logger = logging.getLogger(__name__)

_SYNC_FILENAME = "snaptrade_transactions_sync.json"
_LAST_SYNC_SETTING = "snaptrade_last_sync_at"
_DATE_FORMAT = "%Y%m%d"
_ORDERS_LOOKBACK_BUFFER_DAYS = 5
_UNTIMED_SUFFIXES = ("T00:00:00Z", "T00:00:00+00:00", "T00:00:00.000Z", "T00:00:00.000000Z")
_ISO_DATE_LENGTH = 10


def build_client(provided: dict[str, str], account: Account | None) -> SnapTradeClient:
    """Create a client from provided values, falling back to stored properties.

    Raises:
        ConfigurationError: If a credential is missing or unreadable.
    """
    client_id = resolve_property(provided, account, (SNAPTRADE_CLIENT_ID_KEY,))
    consumer_key = resolve_property(provided, account, (SNAPTRADE_CONSUMER_KEY_KEY,))
    return SnapTradeClient(client_id, consumer_key)


class SnapTradeFileImport:
    """Parses the ``snaptrade.transactions`` JSON envelope."""

    accepted_extensions: frozenset[str] = frozenset({"json"})

    def rejected_extension_message(self, extension: str) -> str | None:
        """SnapTrade accounts accept only JSON payloads."""
        return f"SnapTrade accounts require JSON format (.json), got .{extension}."

    def parse(self, content: bytes, filename: str) -> CanonicalImportBatch:
        """Parse the envelope into a canonical batch."""
        parser = SnapTradeJSONParser()
        executions, corporate_actions = parser.parse_raw(content, filename)
        return CanonicalImportBatch(
            executions=executions,
            corporate_actions=corporate_actions,
            warnings=list(parser.warnings),
        )


class SnapTradeAccountBinding:
    """Rejects payloads that do not belong to the account's linked sub-account."""

    async def bind(self, content: bytes, account: Account, session: AsyncSession) -> bytes:
        """Verify the payload's ``snaptrade_account_id`` against the linked one."""
        del session
        payload = decode_snaptrade_payload(content)
        linked = resolve_optional_property(account, (SNAPTRADE_ACCOUNT_ID_KEY,))
        if not linked:
            raise ImportAccountMismatchError("This account is not linked to a SnapTrade sub-account. Link it in the account settings first.")
        if payload.get("snaptrade_account_id") != linked:
            raise ImportAccountMismatchError("The payload belongs to a different SnapTrade sub-account than the one linked to this account.")
        return content


class SnapTradeRemoteSync:
    """Fetches transactions of the linked sub-account; the payload stays unparsed."""

    async def fetch(self, account: Account, window: SyncWindow, session: AsyncSession) -> FetchedPayload:
        """Fetch history from ``window.from_date`` (or full history) up to today.

        ``window.days`` is ignored on purpose: SnapTrade data is refreshed daily,
        so a start date (or none) is the only meaningful bound.
        """
        client = build_client({}, account)
        snaptrade_account_id = resolve_optional_property(account, (SNAPTRADE_ACCOUNT_ID_KEY,))
        authorization_id = resolve_optional_property(account, (SNAPTRADE_AUTHORIZATION_ID_KEY,))
        if not snaptrade_account_id or not authorization_id:
            raise ConfigurationError("SnapTrade account is not linked to a brokerage account. Link it in the account settings.")

        try:
            authorization = await client.get_authorization(authorization_id)
        except SnapTradeAuthorizationNotFoundError as exc:
            raise ConfigurationError(
                "The SnapTrade brokerage connection no longer exists. Connect and link the brokerage again in the account settings."
            ) from exc
        if authorization.get("disabled") is True:
            raise BrokerReauthorizationRequiredError(
                "The SnapTrade brokerage connection is disabled. Reconnect it and retry the sync.",
                code=SNAPTRADE_AUTHORIZATION_EXPIRED_CODE,
                authorization_id=authorization_id,
            )

        start = datetime.strptime(window.from_date, _DATE_FORMAT).replace(tzinfo=UTC).date() if window.from_date else None
        today = datetime.now(UTC).date()
        transactions = await _fetch_transactions(client, snaptrade_account_id, start, today, authorization_id)
        orders = await _fetch_orders_best_effort(client, snaptrade_account_id, authorization_id) if _has_recent_untimed_date(transactions, today) else []

        synced_at = datetime.now(UTC).isoformat()
        await AccountRepository(session).set_settings_key(
            account.id,
            account.user_id,
            _LAST_SYNC_SETTING,
            synced_at,
        )
        set_committed_value(account, "settings", {**(account.settings or {}), _LAST_SYNC_SETTING: synced_at})

        envelope: dict[str, Any] = {
            "format": SNAPTRADE_ENVELOPE_FORMAT,
            "snaptrade_account_id": snaptrade_account_id,
            "transactions": transactions,
        }
        if orders:
            envelope["orders"] = orders
        return FetchedPayload(content=json.dumps(envelope).encode("utf-8"), filename=_SYNC_FILENAME)


def _has_recent_untimed_date(transactions: list[dict[str, Any]], today: date) -> bool:
    """Return ``True`` when any raw transaction has an untimed date inside the orders lookback."""
    cutoff = today - timedelta(days=SNAPTRADE_ORDERS_LOOKBACK_DAYS + _ORDERS_LOOKBACK_BUFFER_DAYS)
    for txn in transactions:
        raw_date = txn.get("date")
        if not isinstance(raw_date, str) or len(raw_date) < _ISO_DATE_LENGTH:
            continue
        if len(raw_date) != _ISO_DATE_LENGTH and not raw_date.endswith(_UNTIMED_SUFFIXES):
            continue
        try:
            txn_date = date.fromisoformat(raw_date[:_ISO_DATE_LENGTH])
        except ValueError:
            continue
        if txn_date >= cutoff:
            return True
    return False


async def _fetch_orders_best_effort(
    client: SnapTradeClient,
    snaptrade_account_id: str,
    authorization_id: str,
) -> list[dict[str, Any]]:
    """Fetch recent orders for timestamp enrichment; fall back cleanly on non-auth errors."""
    try:
        return list(await client.get_orders(snaptrade_account_id))
    except BrokerReauthorizationRequiredError as exc:
        raise BrokerReauthorizationRequiredError(str(exc), code=exc.code, authorization_id=authorization_id) from exc
    except (ConfigurationError, UpstreamServiceUnavailableError) as exc:
        logger.warning("SnapTrade orders enrichment skipped: %s", exc)
        return []


async def _fetch_transactions(
    client: SnapTradeClient,
    snaptrade_account_id: str,
    start: date | None,
    end: date,
    authorization_id: str,
) -> list[dict[str, Any]]:
    try:
        return list(await client.get_transactions(snaptrade_account_id, start, end))
    except BrokerReauthorizationRequiredError as exc:
        raise BrokerReauthorizationRequiredError(str(exc), code=exc.code, authorization_id=authorization_id) from exc


class SnapTradeConnection:
    """Validates Personal-key credentials with an account-list probe."""

    async def test(self, provided: dict[str, str], account: Account | None, session: AsyncSession) -> None:
        """List sub-accounts using provided or stored credentials."""
        del session
        client = build_client(provided, account)
        await client.list_accounts()


SNAPTRADE_ADAPTER = BrokerAdapter(
    key=BrokerType.SNAPTRADE,
    account_type=AccountType.SNAPTRADE,
    policy=ImportPolicy(account_scoped_identity=True, self_heal_pending_protected_close=False),
    file_import=SnapTradeFileImport(),
    account_binding=SnapTradeAccountBinding(),
    remote_sync=SnapTradeRemoteSync(),
    connection=SnapTradeConnection(),
    supports_scheduled_sync=True,
)
