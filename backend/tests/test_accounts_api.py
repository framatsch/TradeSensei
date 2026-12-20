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

"""Integration tests for the /api/v1/accounts resource.

These tests verify the full HTTP stack for the accounts CRUD endpoints:
list, create, get, update, and delete.  They also verify that accounts
are isolated between users (user A cannot see user B's accounts).

All tests use the ``client`` fixture from ``conftest.py`` which rolls back
the database after every test, keeping them fully isolated from each other.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.broker_raw_transaction import BrokerRawTransaction
from app.models.logical_execution import LogicalExecution
from app.models.trade import AssetClass, Direction, Trade
from app.repositories.broker_raw_transaction_repository import (
    BrokerRawTransactionRepository,
)
from app.services.audit_service import AuditEventService
from app.services.brokers.ibkr.adapter import IBKRConnection
from app.services.brokers.schwab.adapter import SchwabConnection

# ---------------------------------------------------------------------------
# URL constants
# ---------------------------------------------------------------------------

_REGISTER_URL = "/api/v1/auth/register"
_TOKEN_URL = "/api/v1/auth/token"
_PORTFOLIOS_URL = "/api/v1/portfolios"


def _accounts_url(portfolio_id: str) -> str:
    return f"/api/v1/portfolios/{portfolio_id}/accounts"


def _clear_trades_url(portfolio_id: str, account_id: str) -> str:
    return f"{_accounts_url(portfolio_id)}/{account_id}/trades"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _register_and_get_token(
    client: AsyncClient,
    *,
    username: str,
    email: str,
    password: str = "S3cureP@ss99",
) -> str:
    """Register a user and return their JWT access token.

    Args:
        client: The test HTTP client.
        username: Username to register.
        email: Email address to register.
        password: Password to use for both registration and login.

    Returns:
        The ``access_token`` string extracted from the login response.
    """
    reg = await client.post(
        _REGISTER_URL,
        json={"username": username, "email": email, "password": password},
    )
    assert reg.status_code == 201, f"Registration failed: {reg.text}"

    login = await client.post(
        _TOKEN_URL,
        data={"username": username, "password": password},
    )
    assert login.status_code == 200, f"Login failed: {login.text}"
    return str(login.json()["access_token"])


def _auth(token: str) -> dict[str, str]:
    """Return an Authorization header dict for the given Bearer token.

    Args:
        token: The JWT access token string.

    Returns:
        A dict suitable for use as ``headers=`` in an HTTPX request.
    """
    return {"Authorization": f"Bearer {token}"}


async def _create_portfolio(
    client: AsyncClient,
    token: str,
    *,
    name: str,
    base_currency: str = "USD",
) -> str:
    resp = await client.post(
        _PORTFOLIOS_URL,
        json={"name": name, "base_currency": base_currency},
        headers=_auth(token),
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["data"]["id"])


_DEFAULT_ACCOUNT_PAYLOAD = {
    "name": "IBKR Main",
    "type": "ibkr",
    "currency": "USD",
}


# ---------------------------------------------------------------------------
# CRUD tests
# ---------------------------------------------------------------------------


class TestCreateAccount:
    """Integration tests for ``POST /api/v1/portfolios/{id}/accounts``."""

    @pytest.mark.integration
    async def test_create_account_success(self, client: AsyncClient) -> None:
        """POST /accounts must return 201 with an AccountRead envelope.

        The response body must contain a ``data`` object whose fields
        match the submitted payload.  The ``id`` must be a valid UUID and
        ``user_id`` must be present.
        """
        token = await _register_and_get_token(
            client, username="acc_creator", email="creator@example.com"
        )
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Creator Portfolio",
        )
        resp = await client.post(
            _accounts_url(portfolio_id),
            json=_DEFAULT_ACCOUNT_PAYLOAD,
            headers=_auth(token),
        )
        assert resp.status_code == 201

        account = resp.json()["data"]
        assert account["name"] == "IBKR Main"
        assert account["type"] == "ibkr"
        assert account["currency"] == "USD"
        assert account["is_active"] is True
        assert "id" in account
        assert "user_id" in account
        # Ensure the UUID is valid
        uuid.UUID(account["id"])

    @pytest.mark.integration
    async def test_create_account_requires_auth(self, client: AsyncClient) -> None:
        """POST scoped accounts without a token must return 401."""
        resp = await client.post(
            _accounts_url(str(uuid.uuid4())),
            json=_DEFAULT_ACCOUNT_PAYLOAD,
        )
        assert resp.status_code == 401

    @pytest.mark.integration
    async def test_create_account_missing_name_returns_422(
        self, client: AsyncClient
    ) -> None:
        """POST /accounts without the required ``name`` field must return 422."""
        token = await _register_and_get_token(
            client, username="acc_noname", email="noname@example.com"
        )
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="No Name Portfolio",
        )
        resp = await client.post(
            _accounts_url(portfolio_id),
            json={"broker": "IBKR", "currency": "USD"},  # missing name
            headers=_auth(token),
        )
        assert resp.status_code == 422


class TestListAccounts:
    """Integration tests for ``GET /api/v1/portfolios/{id}/accounts``."""

    @pytest.mark.integration
    async def test_list_accounts(self, client: AsyncClient) -> None:
        """GET /accounts must return 200 with a CursorPage of AccountRead objects.

        After creating two accounts the list endpoint must return both of
        them in the ``data.items`` array with the correct total count.
        """
        token = await _register_and_get_token(
            client, username="acc_lister", email="lister@example.com"
        )
        headers = _auth(token)
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Lister Portfolio",
        )

        await client.post(
            _accounts_url(portfolio_id),
            json={"name": "Account A"},
            headers=headers,
        )
        await client.post(
            _accounts_url(portfolio_id),
            json={"name": "Account B"},
            headers=headers,
        )

        resp = await client.get(_accounts_url(portfolio_id), headers=headers)
        assert resp.status_code == 200

        page = resp.json()["data"]
        assert "items" in page
        assert "total" in page
        assert page["total"] == 2
        names = {item["name"] for item in page["items"]}
        assert names == {"Account A", "Account B"}

    @pytest.mark.integration
    async def test_list_accounts_empty_for_new_user(self, client: AsyncClient) -> None:
        """GET /accounts for a brand-new user must return an empty items list."""
        token = await _register_and_get_token(
            client, username="acc_empty", email="empty@example.com"
        )
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Empty Portfolio",
        )
        resp = await client.get(_accounts_url(portfolio_id), headers=_auth(token))
        assert resp.status_code == 200
        assert resp.json()["data"]["items"] == []
        assert resp.json()["data"]["total"] == 0


class TestGetAccount:
    """Integration tests for ``GET /api/v1/portfolios/{id}/accounts/{account_id}``."""

    @pytest.mark.integration
    async def test_get_account_success(self, client: AsyncClient) -> None:
        """GET /accounts/{id} must return 200 with the matching AccountRead.

        The response ``data.id`` must match the UUID from the creation
        response, and the name must match the submitted value.
        """
        token = await _register_and_get_token(
            client, username="acc_getter", email="getter@example.com"
        )
        headers = _auth(token)
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Getter Portfolio",
        )

        create_resp = await client.post(
            _accounts_url(portfolio_id), json={"name": "Fetch Me"}, headers=headers
        )
        account_id = create_resp.json()["data"]["id"]

        resp = await client.get(
            f"{_accounts_url(portfolio_id)}/{account_id}", headers=headers
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["name"] == "Fetch Me"
        assert resp.json()["data"]["id"] == account_id

    @pytest.mark.integration
    async def test_get_account_not_found_returns_404(self, client: AsyncClient) -> None:
        """GET /accounts/{id} for an unknown UUID must return 404.

        A random UUID that was never inserted must not produce a server
        error; the API must return HTTP 404 Not Found.
        """
        token = await _register_and_get_token(
            client, username="acc_404", email="notfound@example.com"
        )
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Not Found Portfolio",
        )
        unknown_id = uuid.uuid4()
        resp = await client.get(
            f"{_accounts_url(portfolio_id)}/{unknown_id}", headers=_auth(token)
        )
        assert resp.status_code == 404


class TestUpdateAccount:
    """Integration tests for scoped account update endpoints."""

    @pytest.mark.integration
    async def test_update_account_success(self, client: AsyncClient) -> None:
        """PATCH /accounts/{id} must return 200 with the updated AccountRead.

        Only the fields included in the request body must change; omitted
        fields must remain at their original values.
        """
        token = await _register_and_get_token(
            client, username="acc_updater", email="updater@example.com"
        )
        headers = _auth(token)
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Updater Portfolio",
        )

        create_resp = await client.post(
            _accounts_url(portfolio_id),
            json={"name": "Before Update", "type": "ibkr", "currency": "USD"},
            headers=headers,
        )
        account_id = create_resp.json()["data"]["id"]

        resp = await client.patch(
            f"{_accounts_url(portfolio_id)}/{account_id}",
            json={"name": "After Update"},
            headers=headers,
        )
        assert resp.status_code == 200
        updated = resp.json()["data"]
        assert updated["name"] == "After Update"
        # Untouched fields must be unchanged
        assert updated["type"] == "ibkr"
        assert updated["currency"] == "USD"

    @pytest.mark.integration
    async def test_update_account_not_found_returns_404(
        self, client: AsyncClient
    ) -> None:
        """PATCH /accounts/{id} for an unknown UUID must return 404."""
        token = await _register_and_get_token(
            client, username="acc_upd404", email="upd404@example.com"
        )
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Update 404 Portfolio",
        )
        unknown_id = uuid.uuid4()
        resp = await client.patch(
            f"{_accounts_url(portfolio_id)}/{unknown_id}",
            json={"name": "Ghost"},
            headers=_auth(token),
        )
        assert resp.status_code == 404


class TestAccountConnectionTest:
    """Integration tests for POST /accounts/test-connection."""

    @pytest.mark.integration
    async def test_test_connection_missing_required_property_returns_400(
        self, client: AsyncClient
    ) -> None:
        token = await _register_and_get_token(
            client, username="acc_conn_missing", email="conn-missing@example.com"
        )
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Connection Portfolio",
        )

        resp = await client.post(
            f"{_accounts_url(portfolio_id)}/test-connection",
            json={
                "type": "ibkr",
                "properties": {"ibkr_flex_query_id": "12345"},
            },
            headers=_auth(token),
        )
        assert resp.status_code == 400
        assert "ibkr_flex_token" in resp.json()["detail"]

    @pytest.mark.integration
    async def test_test_connection_ibkr_success_without_real_broker_keys(
        self,
        client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        token = await _register_and_get_token(
            client,
            username="acc_conn_ok",
            email="conn-ok@example.com",
        )
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Connection OK Portfolio",
        )

        async def _fake_test_ibkr(
            self: IBKRConnection,
            provided: dict[str, str],
            account: object,
            session: object,
        ) -> None:
            del self, account, session
            assert provided["ibkr_flex_token"] == "dummy-token"
            assert provided["ibkr_flex_query_id"] == "dummy-query"

        monkeypatch.setattr(IBKRConnection, "test", _fake_test_ibkr)

        resp = await client.post(
            f"{_accounts_url(portfolio_id)}/test-connection",
            json={
                "type": "ibkr",
                "properties": {
                    "ibkr_flex_token": "dummy-token",
                    "ibkr_flex_query_id": "dummy-query",
                },
            },
            headers=_auth(token),
        )

        assert resp.status_code == 200
        payload = resp.json()["data"]
        assert payload["success"] is True


class TestGetAccountCredentials:
    """Integration tests for GET /accounts/{id}/credentials."""

    @pytest.mark.integration
    async def test_get_account_credentials_returns_plaintext_values(
        self, client: AsyncClient
    ) -> None:
        token = await _register_and_get_token(
            client,
            username="acc_get_creds",
            email="acc-get-creds@example.com",
        )
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Credentials Portfolio",
        )

        create_resp = await client.post(
            _accounts_url(portfolio_id),
            json={
                "name": "IBKR Cred Account",
                "type": "ibkr",
                "properties": {
                    "ibkr_flex_token": "visible-token",
                    "ibkr_flex_query_id": "visible-query-id",
                },
            },
            headers=_auth(token),
        )
        assert create_resp.status_code == 201, create_resp.text
        account_id = create_resp.json()["data"]["id"]

        credentials_resp = await client.get(
            f"{_accounts_url(portfolio_id)}/{account_id}/credentials",
            headers=_auth(token),
        )
        assert credentials_resp.status_code == 200, credentials_resp.text
        properties = credentials_resp.json()["data"]["properties"]
        assert properties["ibkr_flex_token"] == "visible-token"
        assert properties["ibkr_flex_query_id"] == "visible-query-id"

    @pytest.mark.integration
    async def test_test_connection_schwab_success_without_real_broker_keys(
        self,
        client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        token = await _register_and_get_token(
            client,
            username="acc_conn_ok_schwab",
            email="conn-ok-schwab@example.com",
        )
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Connection Schwab Portfolio",
        )

        async def _fake_test_schwab(
            self: SchwabConnection,
            provided: dict[str, str],
            account: object,
            session: object,
        ) -> None:
            del self, account, session
            assert provided["schwab_app_key"] == "dummy-key"
            assert provided["schwab_app_secret"] == "dummy-secret"

        monkeypatch.setattr(SchwabConnection, "test", _fake_test_schwab)

        resp = await client.post(
            f"{_accounts_url(portfolio_id)}/test-connection",
            json={
                "type": "schwab",
                "properties": {
                    "schwab_app_key": "dummy-key",
                    "schwab_app_secret": "dummy-secret",
                },
            },
            headers=_auth(token),
        )

        assert resp.status_code == 200
        payload = resp.json()["data"]
        assert payload["success"] is True


class TestDeleteAccount:
    """Integration tests for scoped account delete endpoints."""

    @pytest.mark.integration
    async def test_delete_account_success(self, client: AsyncClient) -> None:
        """DELETE /accounts/{id} must return 204 and the account must be gone.

        After a successful delete the subsequent GET for the same ID must
        return 404 confirming the row has been removed.
        """
        token = await _register_and_get_token(
            client, username="acc_deleter", email="deleter@example.com"
        )
        headers = _auth(token)
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Delete Portfolio",
        )

        create_resp = await client.post(
            _accounts_url(portfolio_id), json={"name": "Delete Me"}, headers=headers
        )
        account_id = create_resp.json()["data"]["id"]

        del_resp = await client.delete(
            f"{_accounts_url(portfolio_id)}/{account_id}", headers=headers
        )
        assert del_resp.status_code == 204

        # Confirm the account is truly gone
        get_resp = await client.get(
            f"{_accounts_url(portfolio_id)}/{account_id}", headers=headers
        )
        assert get_resp.status_code == 404

    @pytest.mark.integration
    async def test_delete_account_not_found_returns_404(
        self, client: AsyncClient
    ) -> None:
        """DELETE /accounts/{id} for an unknown UUID must return 404."""
        token = await _register_and_get_token(
            client, username="acc_del404", email="del404@example.com"
        )
        portfolio_id = await _create_portfolio(
            client,
            token,
            name="Delete 404 Portfolio",
        )
        unknown_id = uuid.uuid4()
        resp = await client.delete(
            f"{_accounts_url(portfolio_id)}/{unknown_id}", headers=_auth(token)
        )
        assert resp.status_code == 404


class TestClearAccountTrades:
    """Integration tests for scoped account clear-trades endpoint."""

    @staticmethod
    async def _count_rows(
        db_session: AsyncSession,
        model: type[Trade] | type[LogicalExecution] | type[BrokerRawTransaction],
        *conditions: object,
    ) -> int:
        stmt = select(func.count()).select_from(model)
        for condition in conditions:
            stmt = stmt.where(condition)
        result = await db_session.execute(stmt)
        return int(result.scalar_one())

    @pytest.mark.integration
    async def test_clear_account_trades_success_deletes_all_related_data(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
    ) -> None:
        token = await _register_and_get_token(
            client,
            username="acc_clear_owner",
            email="clear-owner@example.com",
        )
        headers = _auth(token)
        portfolio_id = await _create_portfolio(client, token, name="Clear Portfolio")

        create_resp = await client.post(
            _accounts_url(portfolio_id),
            json={"name": "Clearable Account", "type": "ibkr", "currency": "USD"},
            headers=headers,
        )
        assert create_resp.status_code == 201, create_resp.text
        account = create_resp.json()["data"]
        account_id = account["id"]
        user_id = uuid.UUID(account["user_id"])
        account_uuid = uuid.UUID(account_id)

        trade_regular = Trade(
            user_id=user_id,
            account_id=account_uuid,
            symbol="AAPL",
            direction=Direction.LONG,
            asset_class=AssetClass.EQUITY,
            quantity=Decimal("1"),
            entry_price=Decimal("10"),
            opened_at=datetime.now(UTC),
            currency="USD",
            is_manually_edited=False,
        )
        trade_manual = Trade(
            user_id=user_id,
            account_id=account_uuid,
            symbol="MSFT",
            direction=Direction.LONG,
            asset_class=AssetClass.EQUITY,
            quantity=Decimal("1"),
            entry_price=Decimal("20"),
            opened_at=datetime.now(UTC),
            currency="USD",
            is_manually_edited=True,
        )
        execution = LogicalExecution(
            user_id=user_id,
            account_id=account_uuid,
            symbol="AAPL",
            asset_class=AssetClass.EQUITY,
            direction=Direction.LONG,
            quantity=Decimal("1"),
            price=Decimal("10"),
            commission=Decimal("0"),
            executed_at=datetime.now(UTC),
            currency="USD",
            origin="manual",
        )
        raw_txn = BrokerRawTransaction(
            id=f"{user_id}:ibkr:clear-raw-1",
            user_id=user_id,
            account_id=account_uuid,
            broker_type="ibkr",
            symbol="AAPL",
            asset_class=AssetClass.EQUITY,
            direction=Direction.LONG,
            quantity=Decimal("1"),
            price=Decimal("10"),
            commission=Decimal("0"),
            executed_at=datetime.now(UTC),
            currency="USD",
            raw_data={},
        )
        db_session.add_all([trade_regular, trade_manual, execution, raw_txn])
        await db_session.flush()

        clear_resp = await client.delete(
            f"{_clear_trades_url(portfolio_id, account_id)}?acknowledged=true",
            headers=headers,
        )
        assert clear_resp.status_code == 200, clear_resp.text
        payload = clear_resp.json()["data"]
        assert payload["trades_deleted"] == 2
        assert payload["executions_deleted"] == 1

        assert (
            await self._count_rows(
                db_session,
                Trade,
                Trade.user_id == user_id,
                Trade.account_id == account_uuid,
            )
            == 0
        )
        assert (
            await self._count_rows(
                db_session,
                LogicalExecution,
                LogicalExecution.user_id == user_id,
                LogicalExecution.account_id == account_uuid,
            )
            == 0
        )
        assert (
            await self._count_rows(
                db_session,
                BrokerRawTransaction,
                BrokerRawTransaction.user_id == user_id,
                BrokerRawTransaction.account_id == account_uuid,
            )
            == 0
        )

        account_still_exists = await client.get(
            f"{_accounts_url(portfolio_id)}/{account_id}",
            headers=headers,
        )
        assert account_still_exists.status_code == 200

    @pytest.mark.integration
    async def test_clear_account_trades_requires_acknowledgement(
        self,
        client: AsyncClient,
    ) -> None:
        token = await _register_and_get_token(
            client,
            username="acc_clear_ack",
            email="clear-ack@example.com",
        )
        portfolio_id = await _create_portfolio(client, token, name="Ack Portfolio")
        create_resp = await client.post(
            _accounts_url(portfolio_id),
            json={"name": "Ack Account", "type": "manual", "currency": "USD"},
            headers=_auth(token),
        )
        account_id = create_resp.json()["data"]["id"]

        resp = await client.delete(
            _clear_trades_url(portfolio_id, account_id),
            headers=_auth(token),
        )
        assert resp.status_code == 400
        assert "acknowledged=true" in resp.json()["detail"]

    @pytest.mark.integration
    async def test_clear_account_trades_foreign_account_returns_404(
        self,
        client: AsyncClient,
        primary_user: dict[str, Any],
        other_users_account: dict[str, Any],
    ) -> None:
        resp = await client.delete(
            f"{_clear_trades_url(other_users_account['portfolio_id'], other_users_account['id'])}?acknowledged=true",
            headers=primary_user["headers"],
        )
        assert resp.status_code == 404

    @pytest.mark.integration
    async def test_clear_account_trades_rolls_back_on_failure(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        token = await _register_and_get_token(
            client,
            username="acc_clear_rollback",
            email="clear-rollback@example.com",
        )
        headers = _auth(token)
        portfolio_id = await _create_portfolio(client, token, name="Rollback Portfolio")

        create_resp = await client.post(
            _accounts_url(portfolio_id),
            json={"name": "Rollback Account", "type": "ibkr", "currency": "USD"},
            headers=headers,
        )
        account = create_resp.json()["data"]
        account_id = account["id"]
        user_id = uuid.UUID(account["user_id"])
        account_uuid = uuid.UUID(account_id)

        db_session.add(
            Trade(
                user_id=user_id,
                account_id=account_uuid,
                symbol="NVDA",
                direction=Direction.LONG,
                asset_class=AssetClass.EQUITY,
                quantity=Decimal("1"),
                entry_price=Decimal("15"),
                opened_at=datetime.now(UTC),
                currency="USD",
            )
        )
        db_session.add(
            LogicalExecution(
                user_id=user_id,
                account_id=account_uuid,
                symbol="NVDA",
                asset_class=AssetClass.EQUITY,
                direction=Direction.LONG,
                quantity=Decimal("1"),
                price=Decimal("15"),
                commission=Decimal("0"),
                executed_at=datetime.now(UTC),
                currency="USD",
                origin="manual",
            )
        )
        db_session.add(
            BrokerRawTransaction(
                id=f"{user_id}:ibkr:clear-raw-rollback",
                user_id=user_id,
                account_id=account_uuid,
                broker_type="ibkr",
                symbol="NVDA",
                asset_class=AssetClass.EQUITY,
                direction=Direction.LONG,
                quantity=Decimal("1"),
                price=Decimal("15"),
                commission=Decimal("0"),
                executed_at=datetime.now(UTC),
                currency="USD",
                raw_data={},
            )
        )
        await db_session.flush()

        async def _raise_delete(*args: object, **kwargs: object) -> int:
            del args, kwargs
            raise RuntimeError("simulated clear failure")

        monkeypatch.setattr(
            BrokerRawTransactionRepository,
            "delete_by_user_account",
            _raise_delete,
        )

        with pytest.raises(RuntimeError, match="simulated clear failure"):
            async with db_session.begin_nested():
                await client.delete(
                    f"{_clear_trades_url(portfolio_id, account_id)}?acknowledged=true",
                    headers=headers,
                )

        assert (
            await self._count_rows(
                db_session,
                Trade,
                Trade.user_id == user_id,
                Trade.account_id == account_uuid,
            )
            == 1
        )
        assert (
            await self._count_rows(
                db_session,
                LogicalExecution,
                LogicalExecution.user_id == user_id,
                LogicalExecution.account_id == account_uuid,
            )
            == 1
        )
        assert (
            await self._count_rows(
                db_session,
                BrokerRawTransaction,
                BrokerRawTransaction.user_id == user_id,
                BrokerRawTransaction.account_id == account_uuid,
            )
            == 1
        )

    @pytest.mark.integration
    async def test_clear_account_trades_emits_safe_audit_metadata(
        self,
        client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        token = await _register_and_get_token(
            client,
            username="acc_clear_audit",
            email="clear-audit@example.com",
        )
        portfolio_id = await _create_portfolio(client, token, name="Audit Portfolio")
        create_resp = await client.post(
            _accounts_url(portfolio_id),
            json={"name": "Audit Account", "type": "manual", "currency": "USD"},
            headers=_auth(token),
        )
        account_id = create_resp.json()["data"]["id"]

        captured: dict[str, object] = {}

        def _capture_audit(
            self: AuditEventService,
            *,
            action: str,
            metadata: dict[str, object] | None = None,
            **kwargs: object,
        ) -> dict[str, object]:
            del self, kwargs
            captured["action"] = action
            captured["metadata"] = metadata or {}
            return {"action": action}

        monkeypatch.setattr(AuditEventService, "create_audit_event", _capture_audit)

        resp = await client.delete(
            f"{_clear_trades_url(portfolio_id, account_id)}?acknowledged=true",
            headers=_auth(token),
        )
        assert resp.status_code == 200

        assert captured["action"] == "account.trades_cleared"
        metadata = captured["metadata"]
        assert isinstance(metadata, dict)
        assert set(metadata.keys()) == {
            "account_id",
            "trades_deleted",
            "executions_deleted",
        }
        assert not (
            {"pnl", "price", "quantity", "notes", "token", "api_secret"}
            & set(metadata.keys())
        )


# ---------------------------------------------------------------------------
# Cross-user isolation tests
# ---------------------------------------------------------------------------


class TestAccountIsolation:
    """Integration tests verifying that accounts are isolated between users."""

    @pytest.mark.integration
    async def test_accounts_isolated_between_users(self, client: AsyncClient) -> None:
        """User A must receive 404 when requesting User B's account by ID.

        The account repository always filters by ``user_id`` so an account
        owned by user B must be invisible to user A — even if user A knows
        the exact UUID.
        """
        token_a = await _register_and_get_token(
            client, username="user_alpha", email="alpha@example.com"
        )
        token_b = await _register_and_get_token(
            client, username="user_beta", email="beta@example.com"
        )

        portfolio_a = await _create_portfolio(
            client,
            token_a,
            name="Alpha Portfolio",
        )
        portfolio_b = await _create_portfolio(
            client,
            token_b,
            name="Beta Portfolio",
        )

        # User B creates an account
        create_resp = await client.post(
            _accounts_url(portfolio_b),
            json={"name": "User B's Secret Account"},
            headers=_auth(token_b),
        )
        assert create_resp.status_code == 201
        b_account_id = create_resp.json()["data"]["id"]

        # User A tries to GET User B's account by UUID — must get 404
        resp_a = await client.get(
            f"{_accounts_url(portfolio_a)}/{b_account_id}",
            headers=_auth(token_a),
        )
        assert resp_a.status_code == 404

    @pytest.mark.integration
    async def test_list_accounts_shows_only_own_accounts(
        self, client: AsyncClient
    ) -> None:
        """GET /accounts must return only accounts owned by the requesting user.

        After user A and user B each create an account, user A's list must
        contain exactly one item (their own account) and not user B's.
        """
        token_a = await _register_and_get_token(
            client, username="user_gamma", email="gamma@example.com"
        )
        token_b = await _register_and_get_token(
            client, username="user_delta", email="delta@example.com"
        )

        portfolio_a = await _create_portfolio(
            client,
            token_a,
            name="Gamma Portfolio",
        )
        portfolio_b = await _create_portfolio(
            client,
            token_b,
            name="Delta Portfolio",
        )

        await client.post(
            _accounts_url(portfolio_a),
            json={"name": "Gamma's Account"},
            headers=_auth(token_a),
        )
        await client.post(
            _accounts_url(portfolio_b),
            json={"name": "Delta's Account"},
            headers=_auth(token_b),
        )

        resp = await client.get(_accounts_url(portfolio_a), headers=_auth(token_a))
        assert resp.status_code == 200

        items = resp.json()["data"]["items"]
        assert len(items) == 1
        assert items[0]["name"] == "Gamma's Account"


_REMOTE_PROPS = {
    "schwab_token_source": "remote",
    "schwab_token_service_url": "https://tokens.example.com",
    "schwab_token_service_api_key": "fake-service-key",
}


class TestSchwabTokenSourceProperties:
    """Validation and read-back of the Schwab token-source account properties."""

    async def _setup(self, client: AsyncClient, username: str) -> tuple[str, str]:
        token = await _register_and_get_token(client, username=username, email=f"{username}@example.com")
        portfolio_id = await _create_portfolio(client, token, name=f"{username} portfolio")
        return token, portfolio_id

    async def _create_schwab(self, client: AsyncClient, token: str, portfolio_id: str, properties: dict[str, str] | None = None) -> str:
        resp = await client.post(
            _accounts_url(portfolio_id),
            json={"name": "Schwab", "type": "schwab", "properties": properties},
            headers=_auth(token),
        )
        assert resp.status_code == 201, resp.text
        return str(resp.json()["data"]["id"])

    @pytest.mark.integration
    async def test_create_remote_account_and_read_back_credentials(self, client: AsyncClient) -> None:
        token, portfolio_id = await self._setup(client, "tsrc_create")
        account_id = await self._create_schwab(client, token, portfolio_id, _REMOTE_PROPS)

        resp = await client.get(f"{_accounts_url(portfolio_id)}/{account_id}/credentials", headers=_auth(token))
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["properties"] == _REMOTE_PROPS
        assert data["stored_write_only_keys"] == []

    @pytest.mark.integration
    async def test_credentials_of_other_users_account_is_404(self, client: AsyncClient) -> None:
        token, portfolio_id = await self._setup(client, "tsrc_owner")
        account_id = await self._create_schwab(client, token, portfolio_id, _REMOTE_PROPS)
        other_token, other_portfolio_id = await self._setup(client, "tsrc_other")

        resp = await client.get(f"{_accounts_url(other_portfolio_id)}/{account_id}/credentials", headers=_auth(other_token))
        assert resp.status_code == 404
        assert "tokens.example.com" not in resp.text
        assert "fake-service-key" not in resp.text

    @pytest.mark.integration
    @pytest.mark.parametrize(
        "override",
        [
            {"schwab_token_source": "hybrid"},
            {"schwab_token_service_url": "http://tokens.example.com"},
            {"schwab_token_service_url": "https://user:secret@tokens.example.com"},
            {"schwab_token_service_url": "https://tokens.example.com/?x=1"},
            {"schwab_token_service_url": "https://tokens.example.com/#frag"},
        ],
    )
    async def test_create_rejects_invalid_values(self, client: AsyncClient, override: dict[str, str]) -> None:
        token, portfolio_id = await self._setup(client, f"tsrc_inv_{abs(hash(str(override))) % 10**8}")
        resp = await client.post(
            _accounts_url(portfolio_id),
            json={"name": "Schwab", "type": "schwab", "properties": {**_REMOTE_PROPS, **override}},
            headers=_auth(token),
        )
        assert resp.status_code == 422, resp.text

    @pytest.mark.integration
    async def test_update_rejects_other_casing(self, client: AsyncClient) -> None:
        token, portfolio_id = await self._setup(client, "tsrc_case")
        account_id = await self._create_schwab(client, token, portfolio_id)
        resp = await client.patch(
            f"{_accounts_url(portfolio_id)}/{account_id}",
            json={"properties": {"SCHWAB_TOKEN_SERVICE_URL": "https://tokens.example.com"}},
            headers=_auth(token),
        )
        assert resp.status_code == 422, resp.text

    @pytest.mark.integration
    @pytest.mark.parametrize("missing", ["schwab_token_service_url", "schwab_token_service_api_key"])
    async def test_create_remote_requires_url_and_key(self, client: AsyncClient, missing: str) -> None:
        token, portfolio_id = await self._setup(client, f"tsrc_miss_{missing[-7:]}")
        props = {k: v for k, v in _REMOTE_PROPS.items() if k != missing}
        resp = await client.post(
            _accounts_url(portfolio_id),
            json={"name": "Schwab", "type": "schwab", "properties": props},
            headers=_auth(token),
        )
        assert resp.status_code == 422, resp.text
        assert missing in resp.text

    @pytest.mark.integration
    async def test_update_to_remote_uses_stored_values_and_requires_missing(self, client: AsyncClient) -> None:
        token, portfolio_id = await self._setup(client, "tsrc_upd")
        account_id = await self._create_schwab(
            client,
            token,
            portfolio_id,
            {"schwab_token_service_url": "https://tokens.example.com", "schwab_token_service_api_key": "fake-service-key"},
        )
        url = f"{_accounts_url(portfolio_id)}/{account_id}"
        ok = await client.patch(url, json={"properties": {"schwab_token_source": "remote"}}, headers=_auth(token))
        assert ok.status_code == 200, ok.text

        blank = await client.patch(url, json={"properties": {"schwab_token_service_api_key": " "}}, headers=_auth(token))
        assert blank.status_code == 422, blank.text

    @pytest.mark.integration
    async def test_update_to_remote_without_stored_values_is_rejected(self, client: AsyncClient) -> None:
        token, portfolio_id = await self._setup(client, "tsrc_upd_miss")
        account_id = await self._create_schwab(client, token, portfolio_id)
        resp = await client.patch(
            f"{_accounts_url(portfolio_id)}/{account_id}",
            json={"properties": {"schwab_token_source": "remote"}},
            headers=_auth(token),
        )
        assert resp.status_code == 422, resp.text
        assert "schwab_token_service_url" in resp.text

    @pytest.mark.integration
    async def test_non_schwab_account_types_are_rejected(self, client: AsyncClient) -> None:
        token, portfolio_id = await self._setup(client, "tsrc_type")
        created = await client.post(
            _accounts_url(portfolio_id),
            json={"name": "IBKR", "type": "ibkr", "properties": {"schwab_token_source": "local"}},
            headers=_auth(token),
        )
        assert created.status_code == 422, created.text

        ibkr = await client.post(_accounts_url(portfolio_id), json={"name": "IBKR", "type": "ibkr"}, headers=_auth(token))
        assert ibkr.status_code == 201, ibkr.text
        account_id = ibkr.json()["data"]["id"]
        url = f"{_accounts_url(portfolio_id)}/{account_id}"
        by_stored_type = await client.patch(url, json={"properties": {"schwab_token_source": "local"}}, headers=_auth(token))
        assert by_stored_type.status_code == 422, by_stored_type.text
        by_new_type = await client.patch(
            url, json={"type": "manual", "properties": {"schwab_token_service_url": "https://tokens.example.com"}}, headers=_auth(token)
        )
        assert by_new_type.status_code == 422, by_new_type.text


class TestSchwabTokenSourceScenarioGaps:
    """Remaining scenario coverage for the token-source properties."""

    @pytest.mark.integration
    async def test_update_rejects_invalid_token_source(self, client: AsyncClient) -> None:
        token = await _register_and_get_token(client, username="tsrc_upd_inv", email="tsrc_upd_inv@example.com")
        portfolio_id = await _create_portfolio(client, token, name="tsrc_upd_inv portfolio")
        created = await client.post(_accounts_url(portfolio_id), json={"name": "Schwab", "type": "schwab"}, headers=_auth(token))
        account_id = created.json()["data"]["id"]
        response = await client.patch(
            f"{_accounts_url(portfolio_id)}/{account_id}", json={"properties": {"schwab_token_source": "hybrid"}}, headers=_auth(token)
        )
        assert response.status_code == 422, response.text

    @pytest.mark.integration
    async def test_cluster_internal_http_url_is_accepted_through_the_api(self, client: AsyncClient) -> None:
        token = await _register_and_get_token(client, username="tsrc_svc_url", email="tsrc_svc_url@example.com")
        portfolio_id = await _create_portfolio(client, token, name="tsrc_svc_url portfolio")
        response = await client.post(
            _accounts_url(portfolio_id),
            json={
                "name": "Schwab",
                "type": "schwab",
                "properties": {**_REMOTE_PROPS, "schwab_token_service_url": "http://token-service.example.svc.cluster.local:8000"},
            },
            headers=_auth(token),
        )
        assert response.status_code == 201, response.text
