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


"""Unit tests for SnapTrade account rules (schemas, credentials, link service, adapter).

Database-backed API tests are not part of this module; repositories and
SnapTrade HTTP calls are mocked.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.core.constants import (
    SNAPTRADE_ACCOUNT_ID_KEY,
    SNAPTRADE_AUTHORIZATION_ID_KEY,
    SNAPTRADE_BOUND_ACCOUNT_ID_KEY,
    SNAPTRADE_CLIENT_ID_KEY,
    SNAPTRADE_CONSUMER_KEY_KEY,
)
from app.core.exceptions import (
    AccountLinkConflictError,
    AccountNotFoundError,
    BrokerReauthorizationRequiredError,
    ConfigurationError,
    ImportAccountMismatchError,
    SnapTradeSubAccountNotFoundError,
    UpstreamServiceUnavailableError,
)
from app.models.account import Account, AccountType
from app.models.account_property import AccountProperty
from app.schemas.account import AccountCreate, AccountUpdate
from app.schemas.snaptrade import SnapTradeCredentialsRequest
from app.services.account_service import AccountService, _build_account_read
from app.services.brokers.contracts import SyncWindow
from app.services.brokers.snaptrade.adapter import SnapTradeAccountBinding, SnapTradeRemoteSync
from app.services.snaptrade_link_service import SnapTradeLinkService
from app.utils.encryption import encrypt_token
from app.utils.parsers.snaptrade_json import SNAPTRADE_ENVELOPE_FORMAT
from app.utils.snaptrade_client import SnapTradeAuthorizationNotFoundError

pytestmark = pytest.mark.unit

USER = uuid.uuid4()
PORTFOLIO = uuid.uuid4()


def _account(props: dict[str, str], *, type_: AccountType = AccountType.SNAPTRADE, name: str = "ST", active: bool = True) -> Account:
    account = Account(
        id=uuid.uuid4(),
        user_id=USER,
        portfolio_id=PORTFOLIO,
        name=name,
        type=type_,
        currency="USD",
        is_active=active,
        settings={},
    )
    account.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    account.properties = [AccountProperty(account_id=account.id, key=k, value=encrypt_token(v)) for k, v in props.items()]
    return account


CREDS = {SNAPTRADE_CLIENT_ID_KEY: "cid", SNAPTRADE_CONSUMER_KEY_KEY: "secret"}
LINK = {SNAPTRADE_ACCOUNT_ID_KEY: "sub-1", SNAPTRADE_AUTHORIZATION_ID_KEY: "auth-1"}


# -- schemas ---------------------------------------------------------------


def test_copy_credentials_requires_snaptrade_type_and_no_properties() -> None:
    source = uuid.uuid4()
    with pytest.raises(ValidationError):
        AccountCreate(name="a", type=AccountType.IBKR, copy_credentials_from_account_id=source)
    with pytest.raises(ValidationError):
        AccountCreate(name="a", type=AccountType.SNAPTRADE, copy_credentials_from_account_id=source, properties=CREDS)
    assert AccountCreate(name="a", type=AccountType.SNAPTRADE, copy_credentials_from_account_id=source).properties is None


def test_link_keys_and_account_number_rejected_on_create_and_patch() -> None:
    with pytest.raises(ValidationError):
        AccountCreate(name="a", type=AccountType.SNAPTRADE, properties={SNAPTRADE_ACCOUNT_ID_KEY: "x"})
    with pytest.raises(ValidationError):
        AccountCreate(name="a", type=AccountType.SNAPTRADE, properties={SNAPTRADE_BOUND_ACCOUNT_ID_KEY: "x"})
    with pytest.raises(ValidationError):
        AccountCreate(name="a", type=AccountType.SNAPTRADE, account_number="123")
    with pytest.raises(ValidationError):
        AccountUpdate(properties={SNAPTRADE_AUTHORIZATION_ID_KEY: "x"})


# -- account read / credentials -------------------------------------------


def test_has_api_keys_requires_credentials_and_link() -> None:
    unlinked = _build_account_read(_account(CREDS), True)
    linked = _build_account_read(_account({**CREDS, **LINK}), True)
    assert unlinked.has_api_keys is False
    assert unlinked.snaptrade_link is None
    assert linked.has_api_keys is True
    assert linked.snaptrade_link is not None
    assert linked.snaptrade_link.snaptrade_account_id == "sub-1"


async def test_credentials_hide_consumer_key_and_link_keys() -> None:
    account = _account({**CREDS, **LINK, SNAPTRADE_BOUND_ACCOUNT_ID_KEY: "sub-1"})
    service = AccountService(AsyncMock())
    service._repo = MagicMock(get_by_id_with_properties=AsyncMock(return_value=account))

    result = await service.get_account_credentials(account.id, USER, PORTFOLIO)

    assert result.properties == {SNAPTRADE_CLIENT_ID_KEY: "cid"}
    assert result.stored_write_only_keys == [SNAPTRADE_CONSUMER_KEY_KEY]


async def test_blank_consumer_key_patch_keeps_stored_secret() -> None:
    account = _account(CREDS)
    service = AccountService(AsyncMock())
    repo = MagicMock(
        get_by_id=AsyncMock(side_effect=[account, account]),
        update=AsyncMock(return_value=account),
        upsert_property=AsyncMock(),
        update_settings=AsyncMock(),
    )
    service._repo = repo
    service._run_repo = MagicMock(list_latest_runs_for_accounts=AsyncMock(return_value=[]))

    await service.update_account(
        account.id,
        AccountUpdate(properties={SNAPTRADE_CONSUMER_KEY_KEY: "   ", SNAPTRADE_CLIENT_ID_KEY: "new"}),
        USER,
        PORTFOLIO,
    )

    keys = [call.args[2] for call in repo.upsert_property.await_args_list]
    assert keys == [SNAPTRADE_CLIENT_ID_KEY]


@pytest.mark.parametrize(("current", "target"), [(AccountType.SNAPTRADE, AccountType.IBKR), (AccountType.IBKR, AccountType.SNAPTRADE)])
async def test_type_change_to_or_from_snaptrade_rejected(current: AccountType, target: AccountType) -> None:
    account = _account({}, type_=current)
    service = AccountService(AsyncMock())
    service._repo = MagicMock(get_by_id=AsyncMock(return_value=account))
    with pytest.raises(ConfigurationError):
        await service.update_account(account.id, AccountUpdate(type=target), USER, PORTFOLIO)


async def test_copy_credentials_copies_only_credential_keys() -> None:
    source = _account({**CREDS, **LINK})
    service = AccountService(AsyncMock())
    service._repo = MagicMock(get_by_id_with_properties=AsyncMock(return_value=source))
    assert await service._copy_snaptrade_credentials(source.id, USER) == {
        SNAPTRADE_CLIENT_ID_KEY: "cid",
        SNAPTRADE_CONSUMER_KEY_KEY: "secret",
    }


async def test_copy_credentials_errors() -> None:
    service = AccountService(AsyncMock())
    service._repo = MagicMock(get_by_id_with_properties=AsyncMock(return_value=None))
    with pytest.raises(AccountNotFoundError):
        await service._copy_snaptrade_credentials(uuid.uuid4(), USER)
    for source in (_account(CREDS, type_=AccountType.IBKR), _account({SNAPTRADE_CLIENT_ID_KEY: "cid"})):
        service._repo = MagicMock(get_by_id_with_properties=AsyncMock(return_value=source))
        with pytest.raises(ConfigurationError):
            await service._copy_snaptrade_credentials(source.id, USER)


# -- link service ----------------------------------------------------------


def _link_service(target: Account, others: list[Account], *, has_trades: bool = False) -> SnapTradeLinkService:
    service = SnapTradeLinkService(AsyncMock())
    service._session.add = MagicMock()  # type: ignore[method-assign]
    service._repo = MagicMock(
        get_by_id_with_properties=AsyncMock(return_value=target),
        list_by_user_and_type=AsyncMock(return_value=[target, *others]),
        has_trades_or_raw_transactions=AsyncMock(return_value=has_trades),
        upsert_property=AsyncMock(),
        delete_property=AsyncMock(),
    )
    return service


def _patch_remote(accounts: list[dict[str, Any]]) -> Any:
    return patch("app.services.snaptrade_link_service.SnapTradeClient.list_accounts", AsyncMock(return_value=accounts))


REMOTE = {"id": "sub-1", "brokerage_authorization": "auth-1", "institution_name": "Schwab", "number": "X" * 80}


async def test_link_rejects_sub_account_linked_elsewhere_even_if_inactive() -> None:
    target = _account(CREDS)
    other = _account({**CREDS, **LINK}, name="Other", active=False)
    with pytest.raises(AccountLinkConflictError):
        await _link_service(target, [other]).link(target.id, USER, PORTFOLIO, "sub-1")


async def test_link_rejects_switching_sub_account_when_trades_exist() -> None:
    target = _account({**CREDS, SNAPTRADE_BOUND_ACCOUNT_ID_KEY: "sub-0"})
    with pytest.raises(AccountLinkConflictError):
        await _link_service(target, [], has_trades=True).link(target.id, USER, PORTFOLIO, "sub-1")


async def test_relink_same_bound_sub_account_succeeds_and_truncates_number() -> None:
    target = _account({**CREDS, SNAPTRADE_BOUND_ACCOUNT_ID_KEY: "sub-1"})
    service = _link_service(target, [], has_trades=True)
    with _patch_remote([REMOTE]), patch("app.services.snaptrade_link_service.AccountService") as account_service:
        account_service.return_value.get_account = AsyncMock()
        await service.link(target.id, USER, PORTFOLIO, "sub-1")
    assert target.account_number == "X" * 50
    written = {call.args[2] for call in service._repo.upsert_property.await_args_list}
    assert {SNAPTRADE_ACCOUNT_ID_KEY, SNAPTRADE_AUTHORIZATION_ID_KEY, SNAPTRADE_BOUND_ACCOUNT_ID_KEY} <= written


async def test_link_unknown_sub_account_is_404_and_non_snaptrade_is_422() -> None:
    target = _account(CREDS)
    with _patch_remote([]), pytest.raises(SnapTradeSubAccountNotFoundError):
        await _link_service(target, []).link(target.id, USER, PORTFOLIO, "missing")
    ibkr = _account({}, type_=AccountType.IBKR)
    with pytest.raises(ConfigurationError):
        await _link_service(ibkr, []).link(ibkr.id, USER, PORTFOLIO, "sub-1")


async def test_credential_sources_skip_incomplete_and_hide_consumer_key() -> None:
    complete = _account(CREDS, name="A")
    incomplete = _account({SNAPTRADE_CLIENT_ID_KEY: "cid"}, name="B")
    service = SnapTradeLinkService(AsyncMock())
    service._repo = MagicMock(list_by_user_and_type=AsyncMock(return_value=[complete, incomplete]))
    sources = await service.list_credential_sources(USER)
    assert [s.account_name for s in sources] == ["A"]
    assert "secret" not in sources[0].model_dump_json()


async def test_client_requires_credentials() -> None:
    service = SnapTradeLinkService(AsyncMock())
    with pytest.raises(ConfigurationError):
        await service._client(USER, SnapTradeCredentialsRequest(properties={SNAPTRADE_CLIENT_ID_KEY: "cid"}))


# -- adapter ---------------------------------------------------------------


def _envelope(account_id: str) -> bytes:
    return f'{{"format":"{SNAPTRADE_ENVELOPE_FORMAT}","snaptrade_account_id":"{account_id}","transactions":[]}}'.encode()


async def test_binding_requires_matching_sub_account() -> None:
    linked = _account({**CREDS, **LINK})
    binding = SnapTradeAccountBinding()
    assert await binding.bind(_envelope("sub-1"), linked, AsyncMock()) == _envelope("sub-1")
    with pytest.raises(ImportAccountMismatchError):
        await binding.bind(_envelope("other"), linked, AsyncMock())
    with pytest.raises(ImportAccountMismatchError):
        await binding.bind(_envelope("sub-1"), _account(CREDS), AsyncMock())


async def test_sync_unlinked_account_is_configuration_error() -> None:
    with pytest.raises(ConfigurationError):
        await SnapTradeRemoteSync().fetch(_account(CREDS), SyncWindow(days=30), AsyncMock())


async def test_sync_deleted_authorization_is_configuration_error() -> None:
    account = _account({**CREDS, **LINK})
    with (
        patch(
            "app.services.brokers.snaptrade.adapter.SnapTradeClient.get_authorization",
            AsyncMock(side_effect=SnapTradeAuthorizationNotFoundError("gone")),
        ),
        pytest.raises(ConfigurationError) as exc_info,
    ):
        await SnapTradeRemoteSync().fetch(account, SyncWindow(days=30), AsyncMock())
    assert not isinstance(exc_info.value, BrokerReauthorizationRequiredError)


async def test_sync_disabled_authorization_requires_reauthorization() -> None:
    account = _account({**CREDS, **LINK})
    with (
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_authorization", AsyncMock(return_value={"disabled": True})),
        pytest.raises(BrokerReauthorizationRequiredError) as exc_info,
    ):
        await SnapTradeRemoteSync().fetch(account, SyncWindow(days=30), AsyncMock())
    assert exc_info.value.code == "SNAPTRADE_AUTHORIZATION_EXPIRED"
    assert exc_info.value.authorization_id == "auth-1"


async def test_sync_full_history_ignores_days_and_stamps_last_sync() -> None:
    account = _account({**CREDS, **LINK})
    session = AsyncMock()
    session.add = MagicMock()
    get_tx = AsyncMock(return_value=[])
    with (
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_authorization", AsyncMock(return_value={"disabled": False})),
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_transactions", get_tx),
    ):
        payload = await SnapTradeRemoteSync().fetch(account, SyncWindow(days=7), session)
    assert get_tx.await_args.args[1] is None
    assert "snaptrade_last_sync_at" in account.settings
    assert b'"snaptrade_account_id": "sub-1"' in payload.content


async def test_sync_fetches_orders_for_recent_untimed_transaction() -> None:
    account = _account({**CREDS, **LINK})
    session = AsyncMock()
    session.add = MagicMock()
    recent_day = datetime.now(UTC).date().isoformat()
    txns = [{"transaction_id": "t1", "type": "BUY", "date": f"{recent_day}T00:00:00Z"}]
    orders = [{"status": "EXECUTED", "time_executed": f"{recent_day}T14:00:00Z"}]
    get_orders = AsyncMock(return_value=orders)
    with (
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_authorization", AsyncMock(return_value={"disabled": False})),
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_transactions", AsyncMock(return_value=txns)),
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_orders", get_orders),
    ):
        payload = await SnapTradeRemoteSync().fetch(account, SyncWindow(days=30), session)
    get_orders.assert_awaited_once_with("sub-1")
    assert json.loads(payload.content)["orders"] == orders


@pytest.mark.parametrize(
    "txns_fn",
    [
        lambda today: [{"transaction_id": "t1", "type": "BUY", "date": f"{today.isoformat()}T14:30:00Z"}],
        lambda today: [{"transaction_id": "t1", "type": "BUY", "date": f"{(today - timedelta(days=120)).isoformat()}T00:00:00Z"}],
    ],
)
async def test_sync_skips_orders_when_only_timed_or_old_untimed(txns_fn: Any) -> None:
    account = _account({**CREDS, **LINK})
    session = AsyncMock()
    session.add = MagicMock()
    get_orders = AsyncMock(return_value=[])
    with (
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_authorization", AsyncMock(return_value={"disabled": False})),
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_transactions", AsyncMock(return_value=txns_fn(datetime.now(UTC).date()))),
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_orders", get_orders),
    ):
        payload = await SnapTradeRemoteSync().fetch(account, SyncWindow(days=30), session)
    get_orders.assert_not_awaited()
    assert "orders" not in json.loads(payload.content)


@pytest.mark.parametrize("exc", [UpstreamServiceUnavailableError("down"), ConfigurationError("http 400")])
async def test_sync_ignores_non_auth_orders_error(exc: Exception) -> None:
    account = _account({**CREDS, **LINK})
    session = AsyncMock()
    session.add = MagicMock()
    recent_day = datetime.now(UTC).date().isoformat()
    txns = [{"transaction_id": "t1", "type": "BUY", "date": recent_day}]
    with (
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_authorization", AsyncMock(return_value={"disabled": False})),
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_transactions", AsyncMock(return_value=txns)),
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_orders", AsyncMock(side_effect=exc)),
    ):
        payload = await SnapTradeRemoteSync().fetch(account, SyncWindow(days=30), session)
    assert "orders" not in json.loads(payload.content)


async def test_sync_propagates_reauth_from_get_orders() -> None:
    account = _account({**CREDS, **LINK})
    recent_day = datetime.now(UTC).date().isoformat()
    txns = [{"transaction_id": "t1", "type": "BUY", "date": recent_day}]
    with (
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_authorization", AsyncMock(return_value={"disabled": False})),
        patch("app.services.brokers.snaptrade.adapter.SnapTradeClient.get_transactions", AsyncMock(return_value=txns)),
        patch(
            "app.services.brokers.snaptrade.adapter.SnapTradeClient.get_orders",
            AsyncMock(side_effect=BrokerReauthorizationRequiredError("expired", code="SNAPTRADE_AUTHORIZATION_EXPIRED")),
        ),
        pytest.raises(BrokerReauthorizationRequiredError) as exc_info,
    ):
        await SnapTradeRemoteSync().fetch(account, SyncWindow(days=30), AsyncMock())
    assert exc_info.value.authorization_id == "auth-1"
