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

"""Unit tests for BrokerService — all DB and HTTP calls are mocked.

Tests cover the account-centric sync dispatch, property decryption error
handling, trade deduplication logic, normalisation skipping, and error
recording.  No real database or HTTP connections are made.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.exceptions import (
    AccountNotFoundError,
    ConfigurationError,
    UpstreamServiceUnavailableError,
)
from app.models.account import Account, AccountType
from app.models.account_property import AccountProperty
from app.schemas.imports import ImportResult
from app.services.broker_service import BrokerService
from app.services.brokers import credentials
from app.services.brokers.contracts import SyncWindow
from app.services.brokers.schwab.adapter import SchwabConnection, SchwabRemoteSync
from app.services.brokers.schwab.oauth import SchwabOAuth
from app.services.brokers.contracts import BrokerType

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_account_property(key: str, value: str = "encrypted-value") -> AccountProperty:
    """Build a detached :class:`AccountProperty` ORM instance for testing.

    Args:
        key: Property key string (e.g. ``"SCHWAB_APP_KEY"``).
        value: Encrypted value string. Defaults to ``"encrypted-value"``.

    Returns:
        A :class:`AccountProperty` with the given key/value.
    """
    prop = AccountProperty()
    prop.id = uuid.uuid4()  # type: ignore[assignment]
    prop.account_id = uuid.uuid4()  # type: ignore[assignment]
    prop.key = key  # type: ignore[assignment]
    prop.value = value  # type: ignore[assignment]
    return prop


def _make_account(
    account_type: AccountType = AccountType.SCHWAB,
    properties: list[AccountProperty] | None = None,
) -> Account:
    """Build a detached :class:`Account` ORM instance for testing.

    Args:
        account_type: The account broker type. Defaults to ``SCHWAB``.
        properties: List of :class:`AccountProperty` instances to attach.

    Returns:
        An :class:`Account` with the given type and properties.
    """
    account = Account()
    account.id = uuid.uuid4()  # type: ignore[assignment]
    account.user_id = uuid.uuid4()  # type: ignore[assignment]
    account.portfolio_id = uuid.uuid4()  # type: ignore[assignment]
    account.name = "Test Account"  # type: ignore[assignment]
    account.type = account_type  # type: ignore[assignment]
    account.currency = "USD"  # type: ignore[assignment]
    account.is_active = True  # type: ignore[assignment]
    account.properties = properties or []  # type: ignore[assignment]
    return account


async def _sync_via_service(svc: BrokerService, mock_session: AsyncMock, account: Account, days: int) -> Any:
    """Run ``svc.sync_account`` with the account lookup returning ``account``."""
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = account
    mock_session.execute = AsyncMock(return_value=mock_result)
    return await svc.sync_account(account.id, account.user_id, days=days)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Tests: sync_account — routing / not found
# ---------------------------------------------------------------------------


class TestSyncAccountRouting:
    """Unit tests for :meth:`BrokerService.sync_account` dispatch logic."""

    @pytest.mark.unit
    async def test_sync_account_not_found_raises(self) -> None:
        """sync_account() raises AccountNotFoundError when the account is missing.

        When the DB returns no account, the service must raise rather than
        silently returning an empty result.
        """
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_session.execute = AsyncMock(return_value=mock_result)

        svc = BrokerService(mock_session)
        with pytest.raises(AccountNotFoundError):
            await svc.sync_account(uuid.uuid4(), uuid.uuid4())

    @pytest.mark.unit
    async def test_sync_account_manual_raises_configuration_error(self) -> None:
        """sync_account() raises ConfigurationError for MANUAL accounts.

        A MANUAL account has no API integration, so sync must always fail
        with a clear error message.
        """
        mock_session = AsyncMock()
        account = _make_account(AccountType.MANUAL)
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = account
        mock_session.execute = AsyncMock(return_value=mock_result)

        svc = BrokerService(mock_session)
        with pytest.raises(ConfigurationError, match="MANUAL"):
            await svc.sync_account(account.id, account.user_id)  # type: ignore[arg-type]

    @pytest.mark.unit
    @patch("app.services.flex_import_service.FlexImportService")
    @patch("app.services.brokers.credentials.decrypt_token")
    @patch("app.services.brokers.ibkr.adapter.datetime")
    async def test_sync_account_ibkr_success(
        self,
        mock_datetime: MagicMock,
        mock_decrypt: MagicMock,
        mock_flex_cls: MagicMock,
    ) -> None:
        """sync_account() calls FlexImportService for IBKR accounts."""
        from datetime import UTC, datetime, timedelta

        from app.schemas.imports import ImportResult

        fixed_now = datetime(2026, 3, 21, tzinfo=UTC)
        mock_datetime.now.return_value = fixed_now
        mock_datetime.side_effect = lambda *args, **kw: datetime(*args, **kw)  # fallback

        mock_decrypt.side_effect = lambda x: x.replace("encrypted-", "")

        mock_session = AsyncMock()
        prop1 = _make_account_property("ibkr_flex_token", "encrypted-test-token")
        prop2 = _make_account_property("ibkr_flex_query_id", "encrypted-12345")
        account = _make_account(AccountType.IBKR, properties=[prop1, prop2])

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = account
        mock_session.execute = AsyncMock(return_value=mock_result)

        mock_flex_instance = AsyncMock()
        mock_flex_instance.fetch_flex_report.return_value = b"<FlexQueryResponse />"

        import_result = ImportResult(
            broker="ibkr",
            filename="flex_query_12345.xml",
            trades_parsed=2,
            trades_created=2,
            trades_skipped=0,
            warnings=[],
        )

        mock_flex_cls.return_value = mock_flex_instance

        svc = BrokerService(mock_session)
        with patch("app.services.broker_service.ImportService.import_trades", new=AsyncMock(return_value=import_result)) as mock_import:
            result = await svc.sync_account(account.id, account.user_id)  # type: ignore[arg-type]

        mock_flex_cls.assert_called_once_with("test-token")
        expected_from_date = (fixed_now - timedelta(days=30)).strftime("%Y%m%d")
        mock_flex_instance.fetch_flex_report.assert_called_once_with(
            query_id="12345",
            from_date=expected_from_date,
        )
        mock_import.assert_awaited_once_with(
            content=b"<FlexQueryResponse />",
            filename="flex_query_12345.xml",
            broker=BrokerType.IBKR,
            portfolio_id=account.portfolio_id,
            account_id=account.id,
            user_id=account.user_id,
            overwrite_manually_edited=False,
        )
        assert result.imported_count == 2

    @pytest.mark.unit
    @patch("app.services.flex_import_service.FlexImportService")
    @patch("app.services.brokers.credentials.decrypt_token")
    async def test_sync_account_ibkr_transient_flex_error_maps_to_upstream_unavailable(
        self,
        mock_decrypt: MagicMock,
        mock_flex_cls: MagicMock,
    ) -> None:
        from app.core.exceptions import FlexAPIError

        mock_decrypt.side_effect = lambda x: x.replace("encrypted-", "")

        mock_session = AsyncMock()
        prop1 = _make_account_property("ibkr_flex_token", "encrypted-test-token")
        prop2 = _make_account_property("ibkr_flex_query_id", "encrypted-12345")
        account = _make_account(AccountType.IBKR, properties=[prop1, prop2])

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = account
        mock_session.execute = AsyncMock(return_value=mock_result)

        mock_flex_instance = AsyncMock()
        mock_flex_instance.fetch_flex_report.side_effect = FlexAPIError(
            "Flex SendRequest failed: Statement could not be generated at this time. Please try again shortly."
        )
        mock_flex_cls.return_value = mock_flex_instance

        svc = BrokerService(mock_session)
        with pytest.raises(UpstreamServiceUnavailableError, match="temporarily unavailable"):
            await svc.sync_account(account.id, account.user_id)  # type: ignore[arg-type]

    @pytest.mark.unit
    @patch("app.services.flex_import_service.FlexImportService")
    @patch("app.services.brokers.credentials.decrypt_token")
    async def test_sync_account_ibkr_rate_limit_maps_to_upstream_unavailable(
        self,
        mock_decrypt: MagicMock,
        mock_flex_cls: MagicMock,
    ) -> None:
        """IBKR rate-limit errors (error 1019) must map to 503, not a plain config error."""
        from app.core.exceptions import RateLimitError

        mock_decrypt.side_effect = lambda x: x.replace("encrypted-", "")

        mock_session = AsyncMock()
        prop1 = _make_account_property("ibkr_flex_token", "encrypted-test-token")
        prop2 = _make_account_property("ibkr_flex_query_id", "encrypted-12345")
        account = _make_account(AccountType.IBKR, properties=[prop1, prop2])

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = account
        mock_session.execute = AsyncMock(return_value=mock_result)

        mock_flex_instance = AsyncMock()
        mock_flex_instance.fetch_flex_report.side_effect = RateLimitError("rate limited", wait_seconds=900)
        mock_flex_cls.return_value = mock_flex_instance

        svc = BrokerService(mock_session)
        with pytest.raises(UpstreamServiceUnavailableError, match="rate limit reached"):
            await svc.sync_account(account.id, account.user_id)  # type: ignore[arg-type]

    @pytest.mark.unit
    @patch("app.services.flex_import_service.FlexImportService")
    @patch("app.services.brokers.credentials.decrypt_token")
    async def test_sync_account_ibkr_non_transient_flex_error_stays_configuration_error(
        self,
        mock_decrypt: MagicMock,
        mock_flex_cls: MagicMock,
    ) -> None:
        """A genuine (non-transient) Flex config error must NOT be reported as upstream-unavailable.

        Regression guard distinguishing this from the transient-error test
        above: only messages matching the known transient markers should
        become ``UpstreamServiceUnavailableError``; everything else stays
        a plain ``ConfigurationError`` (mapped to HTTP 400 by the API layer).
        """
        from app.core.exceptions import FlexAPIError

        mock_decrypt.side_effect = lambda x: x.replace("encrypted-", "")

        mock_session = AsyncMock()
        prop1 = _make_account_property("ibkr_flex_token", "encrypted-test-token")
        prop2 = _make_account_property("ibkr_flex_query_id", "encrypted-12345")
        account = _make_account(AccountType.IBKR, properties=[prop1, prop2])

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = account
        mock_session.execute = AsyncMock(return_value=mock_result)

        mock_flex_instance = AsyncMock()
        mock_flex_instance.fetch_flex_report.side_effect = FlexAPIError("Flex SendRequest failed: invalid query id")
        mock_flex_cls.return_value = mock_flex_instance

        svc = BrokerService(mock_session)
        with pytest.raises(ConfigurationError, match="IBKR Flex API error") as exc_info:
            await svc.sync_account(account.id, account.user_id)  # type: ignore[arg-type]

        assert not isinstance(exc_info.value, UpstreamServiceUnavailableError)


class TestConnectionValidation:
    """Unit tests for BrokerService.test_connection."""

    @pytest.mark.unit
    async def test_test_connection_ibkr_uses_provided_properties(self) -> None:
        """Provided IBKR credentials should be used without DB account lookup."""
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)

        request = MagicMock()
        request.type = "ibkr"
        request.properties = {
            "ibkr_flex_token": "token-1",
            "ibkr_flex_query_id": "query-1",
        }
        request.account_id = None

        with patch("app.services.flex_import_service.FlexImportService") as mock_flex_cls:
            mock_flex_instance = MagicMock()
            mock_flex_instance.fetch_flex_report = AsyncMock(return_value=b"<xml/>")
            mock_flex_cls.return_value = mock_flex_instance

            result = await svc.test_connection(request, uuid.uuid4(), uuid.uuid4())

        assert result.success is True
        mock_flex_cls.assert_called_once_with("token-1")
        mock_flex_instance.fetch_flex_report.assert_awaited_once_with(
            query_id="query-1",
            from_date=None,
        )


class TestFlexSendRequestFallback:
    """Unit tests for Flex send-request fallback behavior."""

    @pytest.mark.unit
    async def test_send_request_keeps_period_and_raises_on_non_transient_error(self) -> None:
        """Non-transient SendRequest errors should be raised and period sent as days."""
        from app.core.exceptions import FlexAPIError
        from app.services.flex_import_service import FlexImportService

        svc = FlexImportService("token-1")

        mock_client = AsyncMock()
        error = FlexAPIError("invalid query id")
        from_date = (datetime.now(UTC).date() - timedelta(days=7)).strftime("%Y%m%d")

        with (
            patch.object(
                svc,
                "_send_request_once",
                new=AsyncMock(side_effect=error),
            ) as mock_send_once,
            pytest.raises(FlexAPIError, match="invalid query id"),
        ):
            await svc._send_request(
                client=mock_client,
                query_id="query-1",
                from_date=from_date,
            )

        assert mock_send_once.await_count == 1
        first_call = mock_send_once.await_args_list[0].kwargs
        assert first_call["params"] == {
            "t": "token-1",
            "q": "query-1",
            "v": "3",
            "period": "7",
        }

    @pytest.mark.unit
    async def test_send_request_does_not_retry_transient_generation_error(self) -> None:
        """Transient IBKR generation errors must NOT be retried in-process.

        Regression guard: a tight local retry loop was observed to itself
        trip IBKR's stricter "Too many failed attempts" account-level
        lockout by presenting as a rapid-fire burst against the
        SendRequest endpoint. IBKR's own guidance for "please try again
        shortly" is to wait minutes, not seconds, so this must surface
        immediately and let the caller decide when to retry.
        """
        from app.core.exceptions import FlexAPIError
        from app.services.flex_import_service import FlexImportService

        svc = FlexImportService("token-1")

        mock_client = AsyncMock()
        transient_error = FlexAPIError("Flex SendRequest failed: Statement could not be generated at this time. Please try again shortly.")

        with (
            patch.object(
                svc,
                "_send_request_once",
                new=AsyncMock(side_effect=transient_error),
            ) as mock_send_once,
            patch("app.services.flex_import_service.asyncio.sleep", new=AsyncMock()) as mock_sleep,
            pytest.raises(FlexAPIError, match="Statement could not be generated"),
        ):
            await svc._send_request(
                client=mock_client,
                query_id="query-1",
                from_date=None,
            )

        assert mock_send_once.await_count == 1
        mock_sleep.assert_not_awaited()


# ---------------------------------------------------------------------------
# Tests: _get_property
# ---------------------------------------------------------------------------


class TestGetProperty:
    """Unit tests for :func:`app.services.brokers.credentials.get_property`."""

    @pytest.mark.unit
    async def test_get_property_missing_raises(self) -> None:
        """_get_property() raises ConfigurationError for a missing key.

        When the account has no property with the requested key, the service
        must raise a descriptive :class:`ConfigurationError`.
        """
        account = _make_account(properties=[])

        with pytest.raises(ConfigurationError, match="SCHWAB_APP_KEY"):
            credentials.get_property(account, "SCHWAB_APP_KEY")  # type: ignore[arg-type]

    @pytest.mark.unit
    async def test_get_property_decrypt_failure_raises(self) -> None:
        """_get_property() raises ConfigurationError when decryption fails.

        If the stored value cannot be decrypted (e.g. key rotation), the
        service must raise a :class:`ConfigurationError` with context.
        """
        prop = _make_account_property("SCHWAB_APP_KEY", "bad-ciphertext")
        account = _make_account(properties=[prop])

        with (
            patch(
                "app.services.brokers.credentials.decrypt_token",
                side_effect=Exception("invalid token"),
            ),
            pytest.raises(ConfigurationError, match="SCHWAB_APP_KEY"),
        ):
            credentials.get_property(account, "SCHWAB_APP_KEY")  # type: ignore[arg-type]

    @pytest.mark.unit
    async def test_get_property_success(self) -> None:
        """_get_property() returns the decrypted value for an existing key.

        When the property exists and decryption succeeds, the plaintext
        value must be returned.
        """
        prop = _make_account_property("SCHWAB_APP_KEY", "encrypted-abc")
        account = _make_account(properties=[prop])

        with patch("app.services.brokers.credentials.decrypt_token", return_value="plaintext-key"):
            result = credentials.get_property(account, "SCHWAB_APP_KEY")  # type: ignore[arg-type]

        assert result == "plaintext-key"


class TestSchwabSyncTransactions:
    """Unit tests for Schwab sync transactions path (Part 2)."""

    @pytest.mark.unit
    async def test_sync_schwab_matches_configured_account_number(self) -> None:
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        prop_key = _make_account_property("SCHWAB_APP_KEY", "encrypted-app-key")
        prop_secret = _make_account_property("SCHWAB_APP_SECRET", "encrypted-app-secret")
        account = _make_account(AccountType.SCHWAB, properties=[prop_key, prop_secret])
        account.account_number = "45302130"  # type: ignore[attr-defined]

        svc = BrokerService(mock_session)
        import_result = ImportResult(
            broker="schwab",
            filename="schwab_transactions_sync.json",
            trades_parsed=2,
            trades_created=2,
            trades_skipped=1,
            warnings=["warn-1"],
            raw_transactions_created=2,
            raw_suppressed_skipped=0,
            raw_deleted_skipped=0,
        )

        with (
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch.object(SchwabOAuth, "get_valid_access_token", new=AsyncMock(return_value="access-token")),
            patch(
                "app.services.brokers.schwab.adapter.SchwabClient.get_account_numbers",
                new=AsyncMock(return_value=[{"accountNumber": "45302130", "hashValue": "hash-1"}]),
            ),
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_transactions", new=AsyncMock(return_value=[{"activityId": "1"}])),
            patch("app.services.broker_service.ImportService.import_trades", new=AsyncMock(return_value=import_result)) as mock_import,
        ):
            result = await _sync_via_service(svc, mock_session, account, days=30)

        assert result.imported_count == 2
        assert result.skipped_count == 1
        assert result.errors == ["warn-1"]
        assert mock_import.await_count == 1

    @pytest.mark.unit
    async def test_sync_schwab_imports_all_transactions_from_merged_pages(self) -> None:
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        prop_key = _make_account_property("SCHWAB_APP_KEY", "encrypted-app-key")
        prop_secret = _make_account_property("SCHWAB_APP_SECRET", "encrypted-app-secret")
        account = _make_account(AccountType.SCHWAB, properties=[prop_key, prop_secret])
        account.account_number = "45302130"  # type: ignore[attr-defined]

        svc = BrokerService(mock_session)
        import_result = ImportResult(
            broker="schwab",
            filename="schwab_transactions_sync.json",
            trades_parsed=2,
            trades_created=2,
            trades_skipped=0,
            warnings=[],
            raw_transactions_created=2,
            raw_suppressed_skipped=0,
            raw_deleted_skipped=0,
        )

        merged_transactions = [
            {"activityId": 1, "type": "TRADE", "status": "VALID", "transferItems": []},
            {"activityId": 2, "type": "TRADE", "status": "VALID", "transferItems": []},
        ]

        with (
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch.object(SchwabOAuth, "get_valid_access_token", new=AsyncMock(return_value="access-token")),
            patch(
                "app.services.brokers.schwab.adapter.SchwabClient.get_account_numbers",
                new=AsyncMock(return_value=[{"accountNumber": "45302130", "hashValue": "hash-1"}]),
            ),
            patch(
                "app.services.brokers.schwab.adapter.SchwabClient.get_transactions",
                new=AsyncMock(return_value=merged_transactions),
            ),
            patch("app.services.broker_service.ImportService.import_trades", new=AsyncMock(return_value=import_result)) as mock_import,
        ):
            await _sync_via_service(svc, mock_session, account, days=30)

        assert mock_import.await_args is not None
        call_kwargs = mock_import.await_args.kwargs
        payload = call_kwargs["content"].decode("utf-8")
        assert '"activityId": 1' in payload
        assert '"activityId": 2' in payload

    @pytest.mark.unit
    async def test_sync_schwab_single_account_auto_binds_and_audits(self) -> None:
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        prop_key = _make_account_property("SCHWAB_APP_KEY", "encrypted-app-key")
        prop_secret = _make_account_property("SCHWAB_APP_SECRET", "encrypted-app-secret")
        account = _make_account(AccountType.SCHWAB, properties=[prop_key, prop_secret])
        account.account_number = None  # type: ignore[attr-defined]

        svc = BrokerService(mock_session)
        import_result = ImportResult(
            broker="schwab",
            filename="schwab_transactions_sync.json",
            trades_parsed=0,
            trades_created=0,
            trades_skipped=0,
            warnings=[],
            raw_transactions_created=0,
            raw_suppressed_skipped=0,
            raw_deleted_skipped=0,
        )

        with (
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch.object(SchwabOAuth, "get_valid_access_token", new=AsyncMock(return_value="access-token")),
            patch(
                "app.services.brokers.schwab.adapter.SchwabClient.get_account_numbers",
                new=AsyncMock(return_value=[{"accountNumber": "99887766", "hashValue": "hash-2"}]),
            ),
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_transactions", new=AsyncMock(return_value=[])),
            patch("app.services.broker_service.ImportService.import_trades", new=AsyncMock(return_value=import_result)),
            patch("app.services.brokers.schwab.adapter.emit_account_number_bound_audit") as mock_audit,
        ):
            await _sync_via_service(svc, mock_session, account, days=1)

        assert account.account_number == "99887766"  # type: ignore[attr-defined]
        mock_session.add.assert_called_once_with(account)
        mock_session.flush.assert_awaited_once()
        mock_audit.assert_called_once()

    @pytest.mark.unit
    async def test_sync_schwab_multiple_accounts_without_config_raises(self) -> None:
        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        prop_key = _make_account_property("SCHWAB_APP_KEY", "encrypted-app-key")
        prop_secret = _make_account_property("SCHWAB_APP_SECRET", "encrypted-app-secret")
        account = _make_account(AccountType.SCHWAB, properties=[prop_key, prop_secret])
        account.account_number = None  # type: ignore[attr-defined]

        svc = BrokerService(mock_session)

        with (
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch.object(SchwabOAuth, "get_valid_access_token", new=AsyncMock(return_value="access-token")),
            patch(
                "app.services.brokers.schwab.adapter.SchwabClient.get_account_numbers",
                new=AsyncMock(
                    return_value=[
                        {"accountNumber": "45302130", "hashValue": "hash-1"},
                        {"accountNumber": "99887766", "hashValue": "hash-2"},
                    ]
                ),
            ),
            pytest.raises(ConfigurationError, match="multiple Schwab accounts found"),
        ):
            await _sync_via_service(svc, mock_session, account, days=7)

    @pytest.mark.unit
    async def test_test_schwab_uses_account_numbers_probe(self) -> None:
        mock_session = AsyncMock()
        token_prop = _make_account_property("SCHWAB_ACCESS_TOKEN", "encrypted-access")
        refresh_prop = _make_account_property("SCHWAB_REFRESH_TOKEN", "encrypted-refresh")
        account = _make_account(AccountType.SCHWAB, properties=[token_prop, refresh_prop])

        with (
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_account_numbers", new=AsyncMock(return_value=[])) as mock_probe,
            patch.object(SchwabOAuth, "get_valid_access_token", new=AsyncMock(return_value="oauth-token")),
        ):
            await SchwabConnection().test({}, account, mock_session)

        mock_probe.assert_awaited_once_with(access_token="oauth-token")

    @pytest.mark.unit
    async def test_test_schwab_not_connected_raises(self) -> None:
        mock_session = AsyncMock()
        account = _make_account(AccountType.SCHWAB, properties=[])

        with (
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_account_numbers", new=AsyncMock()) as mock_probe,
            pytest.raises(ConfigurationError, match="not connected via OAuth"),
        ):
            await SchwabConnection().test({}, account, mock_session)

        mock_probe.assert_not_awaited()

    @pytest.mark.unit
    async def test_sync_schwab_not_connected_raises(self) -> None:
        mock_session = AsyncMock()
        account = _make_account(AccountType.SCHWAB, properties=[])

        with (
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_transactions", new=AsyncMock()) as mock_transactions,
            pytest.raises(ConfigurationError, match="not connected via OAuth"),
        ):
            await SchwabRemoteSync().fetch(account, SyncWindow(days=30), mock_session)

        mock_transactions.assert_not_awaited()


# ---------------------------------------------------------------------------
# Tests: Schwab OAuth Connect (Tasks 6.1 - 6.4)
# ---------------------------------------------------------------------------


class TestSchwabAccessToken:
    """Unit tests for SchwabOAuth.get_valid_access_token (6.1)."""

    @pytest.mark.unit
    async def test_get_valid_token_passthrough(self) -> None:
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)
        now = datetime.now(UTC)
        future = (now + timedelta(minutes=10)).isoformat()

        prop_access = _make_account_property("SCHWAB_ACCESS_TOKEN", "encrypted-valid-token")
        prop_refresh = _make_account_property("SCHWAB_REFRESH_TOKEN", "encrypted-refresh")
        prop_expires = _make_account_property("SCHWAB_TOKEN_EXPIRES_AT", f"encrypted-{future}")
        account = _make_account(AccountType.SCHWAB, properties=[prop_access, prop_refresh, prop_expires])

        with patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")):
            token = await svc._schwab_oauth.get_valid_access_token(account)

        assert token == "valid-token"

    @pytest.mark.unit
    async def test_get_valid_token_refresh_on_expiry(self) -> None:
        mock_session = AsyncMock()
        mock_session.begin_nested = MagicMock()
        mock_session.begin_nested.return_value.__aenter__ = AsyncMock()
        mock_session.begin_nested.return_value.__aexit__ = AsyncMock()
        svc = BrokerService(mock_session)
        now = datetime.now(UTC)
        past = (now - timedelta(minutes=10)).isoformat()

        prop_access = _make_account_property("SCHWAB_ACCESS_TOKEN", "encrypted-old-token")
        prop_refresh = _make_account_property("SCHWAB_REFRESH_TOKEN", "encrypted-old-refresh")
        prop_expires = _make_account_property("SCHWAB_TOKEN_EXPIRES_AT", f"encrypted-{past}")
        prop_app_key = _make_account_property("SCHWAB_APP_KEY", "encrypted-key")
        prop_app_secret = _make_account_property("SCHWAB_APP_SECRET", "encrypted-secret")
        account = _make_account(AccountType.SCHWAB, properties=[prop_access, prop_refresh, prop_expires, prop_app_key, prop_app_secret])
        account.id = uuid.uuid4()

        mock_session.flush = AsyncMock()
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account

        with (
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch(
                "app.services.brokers.schwab.oauth.SchwabClient.refresh_access_token",
                new=AsyncMock(return_value={"access_token": "new-token", "refresh_token": "new-refresh", "expires_in": 1800}),
            ) as mock_refresh,
            patch.object(svc._schwab_oauth, "_upsert_account_property_encrypted") as mock_upsert,
        ):
            token = await svc._schwab_oauth.get_valid_access_token(account)

        assert token == "new-token"
        mock_refresh.assert_awaited_once()
        assert mock_upsert.await_count == 3  # access, refresh, expires_at

    @pytest.mark.unit
    async def test_get_valid_token_refresh_failure(self) -> None:
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)
        now = datetime.now(UTC)
        past = (now - timedelta(minutes=10)).isoformat()

        prop_access = _make_account_property("SCHWAB_ACCESS_TOKEN", "encrypted-old-token")
        prop_access = _make_account_property("SCHWAB_ACCESS_TOKEN", "encrypted-old-token")
        prop_refresh = _make_account_property("SCHWAB_REFRESH_TOKEN", "encrypted-old-refresh")
        prop_expires = _make_account_property("SCHWAB_TOKEN_EXPIRES_AT", f"encrypted-{past}")
        prop_app_key = _make_account_property("SCHWAB_APP_KEY", "encrypted-key")
        prop_app_secret = _make_account_property("SCHWAB_APP_SECRET", "encrypted-secret")
        account = _make_account(AccountType.SCHWAB, properties=[prop_access, prop_refresh, prop_expires, prop_app_key, prop_app_secret])

        import httpx

        err = httpx.HTTPStatusError("error", request=MagicMock(), response=MagicMock(text="invalid_grant"))

        with (
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch("app.services.brokers.schwab.oauth.SchwabClient.refresh_access_token", new=AsyncMock(side_effect=err)),
            pytest.raises(ConfigurationError, match="Reconnect required via Schwab OAuth"),
        ):
            await svc._schwab_oauth.get_valid_access_token(account)


class TestSchwabAuthorizeAndComplete:
    """Unit/service tests for authorize and paste-complete (6.2)."""

    @pytest.mark.unit
    async def test_start_schwab_authorization(self) -> None:
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)
        account = _make_account(
            AccountType.SCHWAB,
            properties=[_make_account_property("SCHWAB_APP_KEY", "encrypted-key"), _make_account_property("SCHWAB_APP_SECRET", "encrypted-secret")],
        )
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account

        with (
            patch("app.services.brokers.schwab.oauth.settings") as mock_settings,
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch("app.services.brokers.schwab.oauth.generate_pkce_verifier", return_value="verifier"),
            patch("app.services.brokers.schwab.oauth.generate_pkce_challenge", return_value="challenge"),
            patch("app.services.brokers.schwab.oauth.generate_oauth_state", return_value="state"),
            patch("app.services.brokers.schwab.oauth.SchwabClient.get_authorization_url", return_value="https://auth-url"),
            patch.object(svc._schwab_oauth, "_upsert_account_property_encrypted") as mock_upsert,
        ):
            mock_settings.schwab_oauth_mode = "paste"
            mock_settings.schwab_redirect_uri = "https://127.0.0.1"
            url = await svc.start_schwab_authorization(account.id, account.user_id)

        assert url == "https://auth-url"
        assert mock_upsert.await_count == 3  # verifier, state, state_account

    @pytest.mark.unit
    async def test_complete_schwab_connection_paste_mode(self) -> None:
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)
        account = _make_account(
            AccountType.SCHWAB,
            properties=[
                _make_account_property("SCHWAB_APP_KEY", "encrypted-key"),
                _make_account_property("SCHWAB_APP_SECRET", "encrypted-secret"),
                _make_account_property("SCHWAB_OAUTH_STATE", "encrypted-expected-state"),
                _make_account_property("SCHWAB_OAUTH_CODE_VERIFIER", "encrypted-verifier"),
            ],
        )
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account

        with (
            patch("app.services.brokers.schwab.oauth.settings") as mock_settings,
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch.object(svc._schwab_oauth, "_exchange_and_store", new=AsyncMock()) as mock_exchange,
        ):
            mock_settings.schwab_oauth_mode = "paste"
            await svc.complete_schwab_connection(account.id, account.user_id, "https://127.0.0.1?code=abc&state=expected-state")

        mock_exchange.assert_awaited_once_with(account, code="abc", state="expected-state", verifier="verifier")

    @pytest.mark.unit
    async def test_complete_schwab_connection_missing_code_or_state_mismatch(self) -> None:
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)
        account = _make_account(
            AccountType.SCHWAB,
            properties=[
                _make_account_property("SCHWAB_OAUTH_STATE", "encrypted-expected-state"),
            ],
        )
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account

        with patch("app.services.brokers.schwab.oauth.settings") as mock_settings:
            mock_settings.schwab_oauth_mode = "paste"
            with pytest.raises(ConfigurationError, match="missing the authorization code"):
                await svc.complete_schwab_connection(account.id, account.user_id, "https://127.0.0.1?state=expected-state")

            with (
                patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
                pytest.raises(ConfigurationError, match="OAuth state mismatch"),
            ):
                await svc.complete_schwab_connection(account.id, account.user_id, "https://127.0.0.1?code=abc&state=wrong-state")

    @pytest.mark.unit
    async def test_exchange_and_store_failure(self) -> None:
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)
        account = _make_account(
            AccountType.SCHWAB,
            properties=[_make_account_property("SCHWAB_APP_KEY", "encrypted-key"), _make_account_property("SCHWAB_APP_SECRET", "encrypted-secret")],
        )

        with (
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch("app.services.brokers.schwab.oauth.SchwabClient.exchange_code", new=AsyncMock(side_effect=Exception("API down"))),
            pytest.raises(ConfigurationError, match="Schwab OAuth code exchange failed"),
        ):
            await svc._schwab_oauth._exchange_and_store(account, code="abc", state="state", verifier="verifier")


class TestSchwabCallbackComplete:
    """Tests for the callback path (6.3)."""

    @pytest.mark.unit
    async def test_complete_schwab_callback_success(self) -> None:
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)
        account = _make_account(
            AccountType.SCHWAB,
            properties=[
                _make_account_property("SCHWAB_OAUTH_STATE_ACCOUNT", "encrypted-state123"),
                _make_account_property("SCHWAB_OAUTH_STATE", "encrypted-state123"),
                _make_account_property("SCHWAB_OAUTH_CODE_VERIFIER", "encrypted-verifier"),
            ],
        )

        with (
            patch("app.services.brokers.schwab.oauth.settings") as mock_settings,
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch.object(svc._schwab_oauth, "_resolve_account_by_oauth_state", new=AsyncMock(return_value=account)),
            patch.object(svc._schwab_oauth, "_exchange_and_store", new=AsyncMock()) as mock_exchange,
        ):
            mock_settings.schwab_oauth_mode = "callback"
            res = await svc.complete_schwab_callback(code="code123", state="state123")

        assert res == account
        mock_exchange.assert_awaited_once_with(account, code="code123", state="state123", verifier="verifier")

    @pytest.mark.unit
    async def test_complete_schwab_callback_unknown_state(self) -> None:
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)
        with (
            patch("app.services.brokers.schwab.oauth.settings") as mock_settings,
            patch.object(svc._schwab_oauth, "_resolve_account_by_oauth_state", new=AsyncMock(return_value=None)),
            pytest.raises(ConfigurationError, match="could not be matched"),
        ):
            mock_settings.schwab_oauth_mode = "callback"
            await svc.complete_schwab_callback(code="code123", state="unknown")


class TestSchwabStatusAndDisconnect:
    """Service tests for status and disconnect (6.4)."""

    @pytest.mark.unit
    async def test_get_schwab_status(self) -> None:
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)
        account_connected = _make_account(
            AccountType.SCHWAB,
            properties=[
                _make_account_property("SCHWAB_ACCESS_TOKEN", "encrypted-acc"),
                _make_account_property("SCHWAB_REFRESH_TOKEN", "encrypted-ref"),
            ],
        )
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account_connected

        with patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x):
            status = await svc.get_schwab_status(account_connected.id, account_connected.user_id)
            assert status.connected is True

        account_disconnected = _make_account(AccountType.SCHWAB, properties=[])
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account_disconnected
        status2 = await svc.get_schwab_status(account_disconnected.id, account_disconnected.user_id)
        assert status2.connected is False

    @pytest.mark.unit
    async def test_disconnect_schwab(self) -> None:
        mock_session = AsyncMock()
        svc = BrokerService(mock_session)
        account = _make_account(AccountType.SCHWAB)
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account

        with (
            patch.object(svc._schwab_oauth, "_delete_account_property", new=AsyncMock()) as mock_delete,
            patch.object(svc._schwab_oauth._audit, "create_audit_event") as mock_audit,
        ):
            await svc.disconnect_schwab(account.id, account.user_id)

        assert mock_delete.await_count == 9  # 3 tuples (2 keys each) + verifier, state, state_account
        mock_audit.assert_called_once()


# ---------------------------------------------------------------------------
# Tests: Schwab remote token source (token service)
# ---------------------------------------------------------------------------

import json  # noqa: E402
from collections.abc import Callable, Iterator  # noqa: E402

import httpx  # noqa: E402

from app.core.exceptions import BrokerReauthorizationRequiredError, SchwabRequestRejectedError, SchwabTokenSourceRemoteError  # noqa: E402
from app.repositories.account_repository import AccountRepository  # noqa: E402
from app.services.brokers.schwab import token_service  # noqa: E402

_TS_URL = "https://tokens.example.com"
_TS_KEY = "fake-service-key"


def _ts_iso(seconds: float) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def _ts_token(access: str = "ts-token-1", seconds: float = 1800) -> dict[str, str]:
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_at": _ts_iso(seconds),
        "refresh_token_expires_at": _ts_iso(3 * 86400 + 5 * 3600),
        "app_key": "fake-app-key",
    }


def _ts_problem(status: int, code: str, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, json={"code": code, "title": code}, headers=headers)


def _schwab_401() -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://api.schwabapi.test/accounts")
    return httpx.HTTPStatusError("401", request=request, response=httpx.Response(401, request=request))


def _remote_account(extra: list[AccountProperty] | None = None, source: str = "remote") -> Account:
    props = [
        _make_account_property("schwab_token_source", f"encrypted-{source}"),
        _make_account_property("schwab_token_service_url", f"encrypted-{_TS_URL}"),
        _make_account_property("schwab_token_service_api_key", f"encrypted-{_TS_KEY}"),
        *(extra or []),
    ]
    return _make_account(AccountType.SCHWAB, properties=props)


class _TokenService:
    """MockTransport handler that records requests and answers from a queue or a function."""

    def __init__(self, responses: list[httpx.Response] | Callable[[httpx.Request], httpx.Response]) -> None:
        self.responses = responses
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if callable(self.responses):
            return self.responses(request)
        return self.responses.pop(0)


@pytest.fixture
def token_svc(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[list[httpx.Response] | Callable[[httpx.Request], httpx.Response]], _TokenService]]:
    token_service.clear_token_cache()
    monkeypatch.setattr("app.services.brokers.credentials.decrypt_token", lambda x: x.replace("encrypted-", ""))

    def install(responses: list[httpx.Response] | Callable[[httpx.Request], httpx.Response]) -> _TokenService:
        handler = _TokenService(responses)
        monkeypatch.setattr(token_service, "TOKEN_SERVICE_TRANSPORT", httpx.MockTransport(handler))
        return handler

    yield install
    token_service.clear_token_cache()


def _new_session() -> AsyncMock:
    session = AsyncMock()
    session.add = MagicMock()
    return session


def _numbers_patch(side_effect: object) -> object:
    return patch("app.services.brokers.schwab.adapter.SchwabClient.get_account_numbers", new=AsyncMock(side_effect=side_effect))


_ACCOUNTS = [{"accountNumber": "123", "hashValue": "hash-1"}]


class TestSchwabRemoteTokenSourceSync:
    """Remote token source on the sync path."""

    @pytest.mark.unit
    async def test_remote_sync_without_app_credentials_and_nothing_persisted(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token())])
        account = _remote_account()
        mock_session = _new_session()
        mock_session.begin_nested = MagicMock()
        with (
            _numbers_patch([_ACCOUNTS]) as numbers,
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_transactions", new=AsyncMock(return_value=[])) as transactions,
            patch.object(AccountRepository, "upsert_property_unscoped", new=AsyncMock()) as upsert,
            patch.object(AccountRepository, "delete_property_unscoped", new=AsyncMock()) as delete,
        ):
            await SchwabRemoteSync().fetch(account, SyncWindow(days=30), mock_session)

        assert len(service.requests) == 1
        assert service.requests[0].headers["Authorization"] == f"Bearer {_TS_KEY}"
        assert numbers.await_args.kwargs["access_token"] == "ts-token-1"
        assert transactions.await_args.kwargs["access_token"] == "ts-token-1"
        upsert.assert_not_awaited()
        delete.assert_not_awaited()
        mock_session.begin_nested.assert_not_called()

    @pytest.mark.unit
    async def test_local_sync_makes_no_token_service_call(self, token_svc: Any) -> None:
        service = token_svc(lambda _r: pytest.fail("token service must not be called"))
        account = _make_account(
            AccountType.SCHWAB,
            properties=[_make_account_property("SCHWAB_APP_KEY", "encrypted-key"), _make_account_property("SCHWAB_APP_SECRET", "encrypted-secret")],
        )
        with (
            patch.object(SchwabOAuth, "get_valid_access_token", new=AsyncMock(return_value="local-token")),
            _numbers_patch([_ACCOUNTS]),
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_transactions", new=AsyncMock(return_value=[])),
        ):
            await SchwabRemoteSync().fetch(account, SyncWindow(days=30), _new_session())
        assert service.requests == []

    @pytest.mark.unit
    async def test_401_triggers_forced_refresh_with_rejected_expires_at_and_retry(self, token_svc: Any) -> None:
        first = _ts_token("old-token")
        service = token_svc([httpx.Response(200, json=first), httpx.Response(200, json=_ts_token("new-token"))])
        with (
            _numbers_patch([_schwab_401(), _ACCOUNTS]) as numbers,
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_transactions", new=AsyncMock(return_value=[])) as transactions,
        ):
            await SchwabRemoteSync().fetch(_remote_account(), SyncWindow(days=30), _new_session())

        assert [r.method for r in service.requests] == ["GET", "POST"]
        assert service.requests[1].url.path.endswith("/access-token/refresh")
        assert json.loads(service.requests[1].content) == {"rejected_expires_at": first["expires_at"]}
        assert [c.kwargs["access_token"] for c in numbers.await_args_list] == ["old-token", "new-token"]
        assert transactions.await_args.kwargs["access_token"] == "new-token"

    @pytest.mark.unit
    async def test_second_401_fails_without_another_forced_refresh(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token("old")), httpx.Response(200, json=_ts_token("new"))])
        with _numbers_patch([_schwab_401(), _schwab_401()]), pytest.raises(ConfigurationError, match="again after a forced refresh"):
            await SchwabRemoteSync().fetch(_remote_account(), SyncWindow(days=30), _new_session())
        assert [r.method for r in service.requests] == ["GET", "POST"]

    @pytest.mark.unit
    async def test_forced_refresh_happens_once_per_sync_across_reads(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token("t1")), httpx.Response(200, json=_ts_token("t2"))])
        with (
            _numbers_patch([_ACCOUNTS]),
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_transactions", new=AsyncMock(side_effect=[_schwab_401(), _schwab_401()])),
            pytest.raises(ConfigurationError),
        ):
            await SchwabRemoteSync().fetch(_remote_account(), SyncWindow(days=30), _new_session())
        assert [r.method for r in service.requests] == ["GET", "POST"]

    @pytest.mark.unit
    async def test_forced_refresh_rate_limited_is_503_without_retrying_schwab(self, token_svc: Any) -> None:
        token_svc([httpx.Response(200, json=_ts_token()), _ts_problem(429, "REFRESH_RATE_LIMITED", {"Retry-After": "10"})])
        with _numbers_patch([_schwab_401(), _ACCOUNTS]) as numbers, pytest.raises(UpstreamServiceUnavailableError):
            await SchwabRemoteSync().fetch(_remote_account(), SyncWindow(days=30), _new_session())
        assert numbers.await_count == 1

    @pytest.mark.unit
    async def test_non_401_error_does_not_trigger_refresh(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token())])
        request = httpx.Request("GET", "https://api.schwabapi.test/accounts")
        err = httpx.HTTPStatusError("500", request=request, response=httpx.Response(500, request=request))
        with _numbers_patch([err]), pytest.raises(httpx.HTTPStatusError):
            await SchwabRemoteSync().fetch(_remote_account(), SyncWindow(days=30), _new_session())
        assert len(service.requests) == 1

    @pytest.mark.unit
    async def test_reauth_required_is_409_code_then_next_attempt_succeeds(self, token_svc: Any) -> None:
        token_svc([_ts_problem(503, "REAUTH_REQUIRED"), httpx.Response(200, json=_ts_token())])
        account = _remote_account()
        with pytest.raises(BrokerReauthorizationRequiredError) as exc_info:
            await SchwabRemoteSync().fetch(account, SyncWindow(days=30), _new_session())
        assert exc_info.value.code == "SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED"
        assert "token service" in str(exc_info.value).lower()
        assert "Connect" not in str(exc_info.value)
        with _numbers_patch([_ACCOUNTS]), patch("app.services.brokers.schwab.adapter.SchwabClient.get_transactions", new=AsyncMock(return_value=[])):
            payload = await SchwabRemoteSync().fetch(account, SyncWindow(days=30), _new_session())
        assert payload.filename == "schwab_transactions_sync.json"

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("response", "fragment"),
        [
            (_ts_problem(401, "INVALID_SERVICE_KEY"), "rejected"),
            (_ts_problem(403, "SERVICE_KEY_DISABLED"), "disabled"),
            (_ts_problem(403, "APP_NOT_ALLOWED"), "'default'"),
        ],
    )
    async def test_rejected_key_codes_are_configuration_errors(self, token_svc: Any, response: httpx.Response, fragment: str) -> None:
        service = token_svc([response])
        with pytest.raises(ConfigurationError, match=fragment) as exc_info:
            await SchwabRemoteSync().fetch(_remote_account(), SyncWindow(days=30), _new_session())
        assert type(exc_info.value) is ConfigurationError
        assert len(service.requests) == 1

    @pytest.mark.unit
    async def test_transient_failure_without_cached_token_is_503(self, token_svc: Any) -> None:
        token_svc([_ts_problem(503, "UPSTREAM_UNAVAILABLE")])
        with pytest.raises(UpstreamServiceUnavailableError, match="token service"):
            await SchwabRemoteSync().fetch(_remote_account(), SyncWindow(days=30), _new_session())

    @pytest.mark.unit
    async def test_transient_failure_with_cached_token_still_syncs(self, token_svc: Any) -> None:
        token_svc([httpx.Response(200, json=_ts_token("cached", seconds=60)), _ts_problem(503, "UPSTREAM_UNAVAILABLE")])
        account = _remote_account()
        for _ in range(2):
            with (
                _numbers_patch([_ACCOUNTS]) as numbers,
                patch("app.services.brokers.schwab.adapter.SchwabClient.get_transactions", new=AsyncMock(return_value=[])),
            ):
                await SchwabRemoteSync().fetch(account, SyncWindow(days=30), _new_session())
            assert numbers.await_args.kwargs["access_token"] == "cached"

    @pytest.mark.unit
    async def test_switching_back_to_local_uses_stored_tokens(self, token_svc: Any) -> None:
        service = token_svc(lambda _r: pytest.fail("token service must not be called"))
        future = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
        account = _remote_account(
            [
                _make_account_property("SCHWAB_ACCESS_TOKEN", "encrypted-stored-token"),
                _make_account_property("SCHWAB_REFRESH_TOKEN", "encrypted-stored-refresh"),
                _make_account_property("SCHWAB_TOKEN_EXPIRES_AT", f"encrypted-{future}"),
            ],
            source="local",
        )
        token = await BrokerService(AsyncMock())._schwab_oauth.get_valid_access_token(account)
        assert token == "stored-token"
        assert service.requests == []

    @pytest.mark.unit
    async def test_remote_get_valid_access_token_ignores_stored_tokens(self, token_svc: Any) -> None:
        token_svc([httpx.Response(200, json=_ts_token("service-token"))])
        account = _remote_account([_make_account_property("SCHWAB_ACCESS_TOKEN", "encrypted-stale")])
        assert await BrokerService(AsyncMock())._schwab_oauth.get_valid_access_token(account) == "service-token"


class TestSchwabRemoteTokenSourceConnectionTest:
    """Remote token source on the connection test path."""

    @pytest.mark.unit
    async def test_uses_stored_properties_and_needs_no_app_credentials(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token())])
        with _numbers_patch([_ACCOUNTS]) as numbers:
            await SchwabConnection().test({}, _remote_account(), AsyncMock())
        assert numbers.await_args.kwargs["access_token"] == "ts-token-1"
        assert len(service.requests) == 1

    @pytest.mark.unit
    async def test_uses_supplied_values_without_account(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token())])
        provided = {"schwab_token_source": "remote", "schwab_token_service_url": _TS_URL, "schwab_token_service_api_key": "typed-key"}
        with _numbers_patch([_ACCOUNTS]):
            await SchwabConnection().test(provided, None, AsyncMock())
        assert service.requests[0].headers["Authorization"] == "Bearer typed-key"

    @pytest.mark.unit
    async def test_supplied_url_violating_the_rule_sends_no_request(self, token_svc: Any) -> None:
        service = token_svc(lambda _r: pytest.fail("no request expected"))
        provided = {"schwab_token_source": "remote", "schwab_token_service_url": "http://tokens.example.com", "schwab_token_service_api_key": "k"}
        with pytest.raises(ConfigurationError, match="https"):
            await SchwabConnection().test(provided, None, AsyncMock())
        assert service.requests == []

    @pytest.mark.unit
    async def test_missing_key_is_configuration_error(self, token_svc: Any) -> None:
        token_svc([])
        provided = {"schwab_token_source": "remote", "schwab_token_service_url": _TS_URL}
        with pytest.raises(ConfigurationError, match="schwab_token_service_api_key"):
            await SchwabConnection().test(provided, None, AsyncMock())

    @pytest.mark.unit
    async def test_401_is_reported_as_schwab_rejection_without_forced_refresh(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token("a"))])
        with _numbers_patch([_schwab_401()]) as numbers, pytest.raises(SchwabRequestRejectedError) as caught:
            await SchwabConnection().test({}, _remote_account(), AsyncMock())
        assert numbers.await_count == 1
        assert [r.method for r in service.requests] == ["GET"]
        assert (caught.value.status_code, caught.value.app_id, caught.value.source) == (401, "default", "remote")
        assert caught.value.code == "SCHWAB_REQUEST_REJECTED"
        message = str(caught.value)
        assert "Schwab rejected the request (HTTP 401)" in message
        assert "Accounts and Trading" in message
        assert "expired" not in message.lower()

    @pytest.mark.unit
    async def test_403_is_reported_with_app_id_from_client_url(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token())])
        request = httpx.Request("GET", "https://api.schwabapi.test/accounts")
        forbidden = httpx.HTTPStatusError("403", request=request, response=httpx.Response(403, request=request))
        provided = {
            "schwab_token_source": "remote",
            "schwab_token_service_url": f"{_TS_URL}/v1/schwab/apps/order-hub",
            "schwab_token_service_api_key": "typed-key",
        }
        with _numbers_patch([forbidden]), pytest.raises(SchwabRequestRejectedError) as caught:
            await SchwabConnection().test(provided, None, AsyncMock())
        assert (caught.value.status_code, caught.value.app_id) == (403, "order-hub")
        assert "HTTP 403" in str(caught.value)
        assert len(service.requests) == 1

    @pytest.mark.unit
    async def test_rejection_reuses_cached_token_and_never_refreshes(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token())])
        with _numbers_patch([_schwab_401(), _schwab_401()]):
            for _ in range(2):
                with pytest.raises(SchwabRequestRejectedError):
                    await SchwabConnection().test({}, _remote_account(), AsyncMock())
        assert [r.method for r in service.requests] == ["GET"]

    @pytest.mark.unit
    async def test_rejection_changes_nothing_on_the_account(self, token_svc: Any) -> None:
        token_svc([httpx.Response(200, json=_ts_token())])
        session = _new_session()
        account = _remote_account()
        before = [(p.key, p.value) for p in account.properties]
        with _numbers_patch([_schwab_401()]), pytest.raises(SchwabRequestRejectedError):
            await SchwabConnection().test({}, account, session)
        assert [(p.key, p.value) for p in account.properties] == before
        session.add.assert_not_called()
        session.commit.assert_not_awaited()
        session.flush.assert_not_awaited()

    @pytest.mark.unit
    async def test_other_http_status_is_wrapped_not_rejection(self, token_svc: Any) -> None:
        token_svc([httpx.Response(200, json=_ts_token())])
        request = httpx.Request("GET", "https://api.schwabapi.test/accounts")
        server_error = httpx.HTTPStatusError("500", request=request, response=httpx.Response(500, request=request))
        with _numbers_patch([server_error]), pytest.raises(ConfigurationError, match="connection test failed") as caught:
            await SchwabConnection().test({}, _remote_account(), AsyncMock())
        assert not isinstance(caught.value, SchwabRequestRejectedError)

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("response", "expected"),
        [
            (_ts_problem(401, "INVALID_SERVICE_KEY"), "API key was rejected"),
            (_ts_problem(403, "SERVICE_KEY_DISABLED"), "API key is disabled"),
            (_ts_problem(403, "APP_NOT_ALLOWED"), "not allowed to use the app"),
        ],
    )
    async def test_token_service_rejections_are_not_reported_as_schwab_rejection(self, token_svc: Any, response: httpx.Response, expected: str) -> None:
        token_svc([response])
        with _numbers_patch(lambda **_k: pytest.fail("Schwab must not be called")), pytest.raises(ConfigurationError, match=expected) as caught:
            await SchwabConnection().test({}, _remote_account(), AsyncMock())
        assert not isinstance(caught.value, SchwabRequestRejectedError)

    @pytest.mark.unit
    async def test_token_service_unreachable_is_503_error(self, token_svc: Any) -> None:
        def unreachable(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        token_svc(unreachable)
        with _numbers_patch(lambda **_k: pytest.fail("Schwab must not be called")), pytest.raises(UpstreamServiceUnavailableError, match="unavailable"):
            await SchwabConnection().test({}, _remote_account(), AsyncMock())

    @pytest.mark.unit
    async def test_other_failure_is_wrapped(self, token_svc: Any) -> None:
        token_svc([httpx.Response(200, json=_ts_token())])
        with _numbers_patch([RuntimeError("boom")]), pytest.raises(ConfigurationError, match="connection test failed"):
            await SchwabConnection().test({}, _remote_account(), AsyncMock())

    @pytest.mark.unit
    async def test_reauth_required_passes_through_unchanged(self, token_svc: Any) -> None:
        token_svc([_ts_problem(503, "REAUTH_REQUIRED")])
        with pytest.raises(BrokerReauthorizationRequiredError):
            await SchwabConnection().test({}, _remote_account(), AsyncMock())

    @pytest.mark.unit
    async def test_local_test_makes_no_token_service_call(self, token_svc: Any) -> None:
        service = token_svc(lambda _r: pytest.fail("token service must not be called"))
        account = _make_account(
            AccountType.SCHWAB,
            properties=[_make_account_property("SCHWAB_ACCESS_TOKEN", "encrypted-a"), _make_account_property("SCHWAB_REFRESH_TOKEN", "encrypted-r")],
        )
        with _numbers_patch([[]]), patch.object(SchwabOAuth, "get_valid_access_token", new=AsyncMock(return_value="local")):
            await SchwabConnection().test({"schwab_token_source": "local"}, account, AsyncMock())
        assert service.requests == []


class TestSchwabRemoteTokenSourceGuards:
    """Local OAuth actions are refused for remote accounts before anything is written."""

    @pytest.mark.unit
    async def test_actions_refused_without_writes(self, token_svc: Any) -> None:
        token_svc([])
        svc = BrokerService(AsyncMock())
        account = _remote_account()
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account
        with (
            patch.object(svc._schwab_oauth, "_upsert_account_property_encrypted", new=AsyncMock()) as upsert,
            patch.object(svc._schwab_oauth, "_delete_account_property", new=AsyncMock()) as delete,
            patch("app.services.brokers.schwab.oauth.settings") as mock_settings,
        ):
            mock_settings.schwab_oauth_mode = "paste"
            mock_settings.schwab_redirect_uri = "https://127.0.0.1"
            with pytest.raises(SchwabTokenSourceRemoteError) as start_exc:
                await svc.start_schwab_authorization(account.id, account.user_id)
            with pytest.raises(SchwabTokenSourceRemoteError):
                await svc.complete_schwab_connection(account.id, account.user_id, "https://127.0.0.1/?code=c&state=s")
            with pytest.raises(SchwabTokenSourceRemoteError):
                await svc.disconnect_schwab(account.id, account.user_id)
            mock_settings.schwab_oauth_mode = "callback"
            with (
                patch.object(svc._schwab_oauth, "_resolve_account_by_oauth_state", new=AsyncMock(return_value=account)),
                pytest.raises(SchwabTokenSourceRemoteError),
            ):
                await svc.complete_schwab_callback(code="c", state="s")
        assert start_exc.value.code == "SCHWAB_TOKEN_SOURCE_REMOTE"
        upsert.assert_not_awaited()
        delete.assert_not_awaited()


class TestSchwabRemoteTokenSourceStatus:
    """Status for local and remote accounts."""

    async def _status(self, account: Account) -> Any:
        svc = BrokerService(AsyncMock())
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account
        return await svc.get_schwab_status(account.id, account.user_id)

    @pytest.mark.unit
    async def test_local_status_calls_no_token_service(self, token_svc: Any) -> None:
        service = token_svc(lambda _r: pytest.fail("token service must not be called"))
        with patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")):
            status = await self._status(_make_account(AccountType.SCHWAB, properties=[_make_account_property("SCHWAB_ACCESS_TOKEN", "encrypted-a")]))
        assert (status.token_source, status.token_service_state, status.days_remaining, status.refresh_token_expires_at) == ("local", None, None, None)
        assert status.connected is False
        assert service.requests == []

    @pytest.mark.unit
    async def test_remote_connected_reports_whole_days_rounded_down(self, token_svc: Any) -> None:
        body = {"state": "connected", "expires_at": _ts_iso(900), "refresh_token_expires_at": _ts_iso(3 * 86400 + 5 * 3600), "last_refresh_at": None}
        service = token_svc([httpx.Response(200, json=body)])
        status = await self._status(_remote_account())
        assert (status.connected, status.token_source, status.token_service_state, status.days_remaining) == (True, "remote", "connected", 3)
        assert status.refresh_token_expires_at is not None
        assert len(service.requests) == 1
        assert service.requests[0].url.path == "/v1/schwab/apps/default/status"
        assert _TS_KEY not in status.model_dump_json() and _TS_URL not in status.model_dump_json()

    @pytest.mark.unit
    async def test_remote_reauth_required(self, token_svc: Any) -> None:
        token_svc([httpx.Response(200, json={"state": "reauth_required", "refresh_token_expires_at": _ts_iso(-100)})])
        status = await self._status(_remote_account())
        assert (status.connected, status.token_service_state, status.days_remaining) == (False, "reauth_required", 0)

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("response", "expected"),
        [
            (_ts_problem(401, "INVALID_SERVICE_KEY"), "rejected"),
            (_ts_problem(403, "SERVICE_KEY_DISABLED"), "rejected"),
            (_ts_problem(403, "APP_NOT_ALLOWED"), "rejected"),
            (_ts_problem(503, "UPSTREAM_UNAVAILABLE"), "unreachable"),
            (httpx.Response(200, json={"state": "something-new"}), "unreachable"),
            (httpx.Response(200, json={"state": "not_configured"}), "not_configured"),
        ],
    )
    async def test_remote_failure_states(self, token_svc: Any, response: httpx.Response, expected: str) -> None:
        token_svc([response])
        status = await self._status(_remote_account())
        assert (status.connected, status.token_service_state) == (False, expected)
        assert status.days_remaining is None

    @pytest.mark.unit
    async def test_remote_timeout_is_unreachable(self, token_svc: Any) -> None:
        def timeout(_r: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        token_svc(timeout)
        assert (await self._status(_remote_account())).token_service_state == "unreachable"


class TestSchwabRemoteTokenSourceReviewFixes:
    """Status never crashes on a bad stored URL; remote guard precedes the OAuth mode check."""

    @pytest.mark.unit
    async def test_status_with_control_characters_in_stored_url_is_unreachable(self, token_svc: Any) -> None:
        service = token_svc(lambda _r: pytest.fail("no request expected"))
        account = _make_account(
            AccountType.SCHWAB,
            properties=[
                _make_account_property("schwab_token_source", "encrypted-remote"),
                _make_account_property("schwab_token_service_url", "encrypted-https://tokens.exa\x00mple.com"),
                _make_account_property("schwab_token_service_api_key", f"encrypted-{_TS_KEY}"),
            ],
        )
        svc = BrokerService(AsyncMock())
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account
        status = await svc.get_schwab_status(account.id, account.user_id)
        assert (status.connected, status.token_service_state) == (False, "unreachable")
        assert service.requests == []

    @pytest.mark.unit
    async def test_complete_in_callback_mode_is_409_for_remote_account(self, token_svc: Any) -> None:
        token_svc([])
        svc = BrokerService(AsyncMock())
        account = _remote_account()
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account
        with patch("app.services.brokers.schwab.oauth.settings") as mock_settings:
            mock_settings.schwab_oauth_mode = "callback"
            with pytest.raises(SchwabTokenSourceRemoteError):
                await svc.complete_schwab_connection(account.id, account.user_id, "https://127.0.0.1/?code=c&state=s")

    @pytest.mark.unit
    async def test_complete_for_unknown_account_keeps_the_previous_error_order(self, token_svc: Any) -> None:
        token_svc([])
        svc = BrokerService(AsyncMock())
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = None
        with patch("app.services.brokers.schwab.oauth.settings") as mock_settings:
            mock_settings.schwab_oauth_mode = "callback"
            with pytest.raises(ConfigurationError, match="only available in paste mode"):
                await svc.complete_schwab_connection(uuid.uuid4(), uuid.uuid4(), "https://127.0.0.1/?code=c&state=s")
            mock_settings.schwab_oauth_mode = "paste"
            with pytest.raises(AccountNotFoundError):
                await svc.complete_schwab_connection(uuid.uuid4(), uuid.uuid4(), "https://127.0.0.1/?code=c&state=s")

    @pytest.mark.unit
    async def test_complete_in_callback_mode_is_400_for_local_account(self, token_svc: Any) -> None:
        token_svc([])
        svc = BrokerService(AsyncMock())
        account = _make_account(AccountType.SCHWAB)
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account
        with patch("app.services.brokers.schwab.oauth.settings") as mock_settings:
            mock_settings.schwab_oauth_mode = "callback"
            with pytest.raises(ConfigurationError, match="only available in paste mode"):
                await svc.complete_schwab_connection(account.id, account.user_id, "https://127.0.0.1/?code=c&state=s")


class TestStoredApiKeyIsNotSentToANewUrl:
    """Test connection: a stored API key is only reused for the stored URL."""

    @pytest.mark.unit
    async def test_new_url_without_key_is_refused_without_request(self, token_svc: Any) -> None:
        service = token_svc(lambda _r: pytest.fail("no request expected"))
        provided = {"schwab_token_source": "remote", "schwab_token_service_url": "https://other.example.com"}
        with pytest.raises(ConfigurationError, match="API key together with a new"):
            await SchwabConnection().test(provided, _remote_account(), AsyncMock())
        assert service.requests == []

    @pytest.mark.unit
    async def test_same_url_without_key_uses_the_stored_key(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token())])
        provided = {"schwab_token_source": "remote", "schwab_token_service_url": _TS_URL + "/"}
        with _numbers_patch([_ACCOUNTS]):
            await SchwabConnection().test(provided, _remote_account(), AsyncMock())
        assert service.requests[0].headers["Authorization"] == f"Bearer {_TS_KEY}"

    @pytest.mark.unit
    async def test_new_url_with_key_is_used(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token())])
        provided = {"schwab_token_source": "remote", "schwab_token_service_url": "https://other.example.com", "schwab_token_service_api_key": "typed"}
        with _numbers_patch([_ACCOUNTS]):
            await SchwabConnection().test(provided, _remote_account(), AsyncMock())
        assert service.requests[0].url.host == "other.example.com"
        assert service.requests[0].headers["Authorization"] == "Bearer typed"


class TestSchwabTokenSourceScenarioGaps:
    """Scenario coverage: local OAuth works with a blocked token service; two accounts side by side."""

    @pytest.mark.unit
    async def test_local_authorize_and_complete_make_no_token_service_call(self, token_svc: Any) -> None:
        service = token_svc(lambda _r: pytest.fail("token service must not be called"))
        svc = BrokerService(AsyncMock())
        account = _make_account(
            AccountType.SCHWAB,
            properties=[
                _make_account_property("SCHWAB_APP_KEY", "encrypted-key"),
                _make_account_property("SCHWAB_APP_SECRET", "encrypted-secret"),
                _make_account_property("SCHWAB_OAUTH_STATE", "encrypted-state-1"),
                _make_account_property("SCHWAB_OAUTH_CODE_VERIFIER", "encrypted-verifier"),
            ],
        )
        svc._schwab_oauth._account_repo = AsyncMock()
        svc._schwab_oauth._account_repo.get_by_id_with_properties.return_value = account
        with (
            patch("app.services.brokers.schwab.oauth.settings") as mock_settings,
            patch("app.services.brokers.credentials.decrypt_token", side_effect=lambda x: x.replace("encrypted-", "")),
            patch("app.services.brokers.schwab.oauth.SchwabClient.get_authorization_url", return_value="https://auth-url"),
            patch.object(svc._schwab_oauth, "_upsert_account_property_encrypted", new=AsyncMock()),
            patch.object(svc._schwab_oauth, "_exchange_and_store", new=AsyncMock()) as exchange,
        ):
            mock_settings.schwab_oauth_mode = "paste"
            mock_settings.schwab_redirect_uri = "https://127.0.0.1"
            assert await svc.start_schwab_authorization(account.id, account.user_id) == "https://auth-url"
            await svc.complete_schwab_connection(account.id, account.user_id, "https://127.0.0.1/?code=c&state=state-1")
        exchange.assert_awaited_once()
        assert service.requests == []

    @pytest.mark.unit
    async def test_two_accounts_use_their_own_token_source(self, token_svc: Any) -> None:
        service = token_svc([httpx.Response(200, json=_ts_token("remote-token"))])
        local = _make_account(
            AccountType.SCHWAB,
            properties=[_make_account_property("SCHWAB_APP_KEY", "encrypted-key"), _make_account_property("SCHWAB_APP_SECRET", "encrypted-secret")],
        )
        seen: list[str] = []

        async def numbers(self: object, access_token: str) -> list[dict[str, object]]:
            del self
            seen.append(access_token)
            return _ACCOUNTS  # type: ignore[return-value]

        with (
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_account_numbers", new=numbers),
            patch("app.services.brokers.schwab.adapter.SchwabClient.get_transactions", new=AsyncMock(return_value=[])),
            patch.object(SchwabOAuth, "get_valid_access_token", new=AsyncMock(return_value="local-token")),
        ):
            await SchwabRemoteSync().fetch(_remote_account(), SyncWindow(days=30), _new_session())
            await SchwabRemoteSync().fetch(local, SyncWindow(days=30), _new_session())
        assert seen == ["remote-token", "local-token"]
        assert len(service.requests) == 1
