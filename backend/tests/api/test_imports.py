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

import uuid
from datetime import UTC
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from app.api.v1.imports import _get_service, _validate_account_import
from app.core.dependencies import require_portfolio_owner
from app.core.deps import get_session_with_rls
from app.core.exceptions import AccountNotFoundError, ImportNotAllowedError
from app.models.account import Account, AccountType
from app.schemas.imports import FreshStartResult, ImportResult
from app.services.brokers.contracts import BrokerType

pytestmark = pytest.mark.asyncio


@pytest.fixture
def mock_service():
    mock = AsyncMock()
    return mock


@pytest.fixture
def override_dependency(mock_service):
    from app.main import app

    app.dependency_overrides[_get_service] = lambda: mock_service
    app.dependency_overrides[require_portfolio_owner] = lambda: None
    from app.api.v1.imports import _get_flex_service

    app.dependency_overrides[_get_flex_service] = lambda: mock_service
    app.dependency_overrides[get_session_with_rls] = lambda: AsyncMock()
    yield mock_service
    app.dependency_overrides.clear()


async def test_upload_import_success(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    mock_result = ImportResult(
        broker="ibkr",
        filename="test.xml",
        trades_parsed=5,
        trades_created=5,
        trades_skipped=0,
        raw_transactions_created=5,
        raw_suppressed_skipped=0,
        raw_deleted_skipped=0,
        warnings=[],
    )
    override_dependency.import_trades.return_value = mock_result

    with patch("app.api.v1.imports._validate_account_import", return_value=BrokerType.IBKR):
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/upload",
            data={"account_id": str(account_id), "overwrite_manually_edited": "false"},
            files={"file": ("test.xml", b"<xml></xml>", "text/xml")},
            headers=primary_user["headers"],
        )

    assert response.status_code == 200
    assert response.json()["data"]["trades_parsed"] == 5


async def test_upload_import_account_not_found(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    from app.core.exceptions import AccountNotFoundError

    with patch("app.api.v1.imports._validate_account_import", side_effect=AccountNotFoundError("Not found")):
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/upload",
            data={"account_id": str(account_id)},
            files={"file": ("test.xml", b"<xml></xml>", "text/xml")},
            headers=primary_user["headers"],
        )

    assert response.status_code == 404


async def test_upload_import_not_allowed(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    from app.core.exceptions import ImportNotAllowedError

    with patch("app.api.v1.imports._validate_account_import", side_effect=ImportNotAllowedError("Not allowed")):
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/upload",
            data={"account_id": str(account_id)},
            files={"file": ("test.xml", b"<xml></xml>", "text/xml")},
            headers=primary_user["headers"],
        )

    assert response.status_code == 422


async def test_upload_import_trades_too_large(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    large_content = b"0" * (21 * 1024 * 1024)

    with patch("app.api.v1.imports._validate_account_import", return_value=BrokerType.IBKR), patch("app.api.v1.imports.IMPORT_MAX_FILE_SIZE_MB", 20):
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/upload",
            data={"account_id": str(account_id)},
            files={"file": ("test.xml", large_content, "text/xml")},
            headers=primary_user["headers"],
        )

    assert response.status_code == 413


async def test_upload_import_parse_error(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    from app.core.exceptions import ImportParseError

    override_dependency.import_trades.side_effect = ImportParseError("Parse error")

    with patch("app.api.v1.imports._validate_account_import", return_value=BrokerType.IBKR):
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/upload",
            data={"account_id": str(account_id)},
            files={"file": ("test.xml", b"<xml></xml>", "text/xml")},
            headers=primary_user["headers"],
        )

    assert response.status_code == 400


async def test_upload_import_account_mismatch(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    from app.core.exceptions import ImportAccountMismatchError

    override_dependency.import_trades.side_effect = ImportAccountMismatchError("Mismatch")

    with patch("app.api.v1.imports._validate_account_import", return_value=BrokerType.IBKR):
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/upload",
            data={"account_id": str(account_id)},
            files={"file": ("test.xml", b"<xml></xml>", "text/xml")},
            headers=primary_user["headers"],
        )

    assert response.status_code == 422


async def test_upload_import_validation_error(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    # We just need any validation error for mock
    override_dependency.import_trades.side_effect = ValidationError.from_exception_data(title="Test", line_errors=[])

    with patch("app.api.v1.imports._validate_account_import", return_value=BrokerType.IBKR):
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/upload",
            data={"account_id": str(account_id)},
            files={"file": ("test.xml", b"<xml></xml>", "text/xml")},
            headers=primary_user["headers"],
        )

    assert response.status_code == 400


async def test_upload_import_general_exception(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    override_dependency.import_trades.side_effect = Exception("General error")

    with patch("app.api.v1.imports._validate_account_import", return_value=BrokerType.IBKR):
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/upload",
            data={"account_id": str(account_id)},
            files={"file": ("test.xml", b"<xml></xml>", "text/xml")},
            headers=primary_user["headers"],
        )

    assert response.status_code == 400


async def test_fresh_start_success(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    mock_result = FreshStartResult(
        account_id=uuid.uuid4(),
        executions_deleted=5,
        trades_deleted=5,
        import_result=ImportResult(
            broker="ibkr",
            filename="test.xml",
            trades_parsed=5,
            trades_created=5,
            trades_skipped=0,
            raw_transactions_created=5,
            raw_suppressed_skipped=0,
            raw_deleted_skipped=0,
            warnings=[],
        ),
    )
    override_dependency.fresh_start_import.return_value = mock_result

    with patch("app.api.v1.imports._validate_account_import", return_value=BrokerType.IBKR):
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/{account_id}/fresh-start",
            data={"acknowledged": "true"},
            files={"file": ("test.xml", b"<xml></xml>", "text/xml")},
            headers=primary_user["headers"],
        )

    assert response.status_code == 200
    assert response.json()["data"]["executions_deleted"] == 5


async def test_fresh_start_not_acknowledged(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    with patch("app.api.v1.imports._validate_account_import", return_value=BrokerType.IBKR):
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/{account_id}/fresh-start",
            data={"acknowledged": "false"},
            files={"file": ("test.xml", b"<xml></xml>", "text/xml")},
            headers=primary_user["headers"],
        )

    assert response.status_code == 400


async def test_fresh_start_account_not_found_legacy(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()
    from unittest.mock import AsyncMock, patch

    with patch("app.api.v1.imports.AccountRepository.get_by_id", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = None
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/{account_id}/fresh-start",
            data={"broker": "ibkr", "acknowledged": "true"},
            files={"file": ("test.xml", b"x")},
            headers=primary_user["headers"],
        )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_validate_account_import_success(mock_session):
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()
    portfolio_id = uuid.uuid4()
    user_id = uuid.uuid4()

    mock_account = Account(id=account_id, type=AccountType.IBKR)

    with patch("app.services.import_account_service.AccountRepository") as MockRepo:
        mock_repo_instance = MockRepo.return_value
        mock_repo_instance.get_by_id = AsyncMock(return_value=mock_account)

        broker = await _validate_account_import(account_id, portfolio_id, user_id, "xml", mock_session)
        assert broker == BrokerType.IBKR

        # Test not found
        mock_repo_instance.get_by_id.return_value = None
        with pytest.raises(AccountNotFoundError):
            await _validate_account_import(account_id, portfolio_id, user_id, "xml", mock_session)

        # Test manual
        mock_account.type = AccountType.MANUAL
        mock_repo_instance.get_by_id.return_value = mock_account
        with pytest.raises(ImportNotAllowedError):
            await _validate_account_import(account_id, portfolio_id, user_id, "xml", mock_session)

        # Test bad extension
        mock_account.type = AccountType.IBKR
        mock_repo_instance.get_by_id.return_value = mock_account
        with pytest.raises(ImportNotAllowedError):
            await _validate_account_import(account_id, portfolio_id, user_id, "csv", mock_session)

        # Test schwab csv exception
        mock_account.type = AccountType.SCHWAB
        mock_repo_instance.get_by_id.return_value = mock_account
        with pytest.raises(ImportNotAllowedError) as exc_info:
            await _validate_account_import(account_id, portfolio_id, user_id, "csv", mock_session)
        assert "Schwab accounts require JSON format" in str(exc_info.value)


async def test_import_schwab_json(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    from unittest.mock import AsyncMock, patch

    from app.schemas.account import AccountType
    from app.schemas.imports import ImportResult

    override_dependency.import_trades.return_value = ImportResult(
        broker="SCHWAB",
        filename="x.json",
        trades_parsed=1,
        trades_created=1,
        trades_skipped=0,
        raw_transactions_created=1,
        raw_suppressed_skipped=0,
        raw_deleted_skipped=0,
        warnings=[],
    )
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    class MockAccount:
        type = AccountType.SCHWAB

    with patch("app.api.v1.imports.AccountRepository.get_by_id", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = MockAccount()
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/schwab-json?account_id={account_id}", json={"data": {}}, headers=primary_user["headers"]
        )
    assert response.status_code == 200


async def test_suppress_raw_transaction(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    override_dependency.suppress_raw_transaction.return_value = None
    from datetime import datetime
    from decimal import Decimal

    mock_dict = {
        "id": "tx123",
        "account_id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "broker": "IBKR",
        "broker_type": "ibkr",
        "symbol": "AAPL",
        "asset_class": "EQUITY",
        "direction": "LONG",
        "quantity": Decimal("10"),
        "price": Decimal("150"),
        "commission": Decimal("1"),
        "executed_at": datetime.now(UTC),
        "multiplier": Decimal("1"),
        "row_data": "{}",
        "created_at": datetime.now(UTC),
        "suppressed": True,
    }

    from unittest.mock import patch

    with patch("app.api.v1.imports.BrokerRawTransactionRead.model_validate") as mock_validate:
        mock_validate.return_value = mock_dict
        portfolio_id = uuid.uuid4()
        transaction_id = "tx123"

        response = await client.patch(
            f"/api/v1/portfolios/{portfolio_id}/imports/broker-raw-transactions/{transaction_id}/suppress?suppressed=true",
            json={"reason": "test"},
            headers=primary_user["headers"],
        )
    assert response.status_code == 200


async def test_flex_import(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    from app.schemas.imports import ImportResult

    class MockAccount:
        type = AccountType.IBKR

    override_dependency.fetch_flex_report.return_value = b"<FlexQueryResponse />"
    override_dependency.import_trades.return_value = ImportResult(
        broker="IBKR",
        filename="flex",
        trades_parsed=1,
        trades_created=1,
        trades_skipped=0,
        raw_transactions_created=1,
        raw_suppressed_skipped=0,
        raw_deleted_skipped=0,
        warnings=[],
    )
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    with patch("app.api.v1.imports.AccountRepository.get_by_id", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = MockAccount()
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/flex?account_id={account_id}",
            json={"query_id": "test", "token": "test"},
            headers=primary_user["headers"],
        )
    assert response.status_code == 200
    override_dependency.fetch_flex_report.assert_awaited_once_with(
        query_id="test",
        from_date=None,
    )
    override_dependency.import_trades.assert_awaited_once()
    call_kwargs = override_dependency.import_trades.await_args.kwargs
    assert call_kwargs["content"] == b"<FlexQueryResponse />"
    assert call_kwargs["filename"] == "flex_query_test.xml"
    assert call_kwargs["broker"] == BrokerType.IBKR
    assert call_kwargs["portfolio_id"] == portfolio_id
    assert call_kwargs["account_id"] == account_id


async def test_fresh_start_account_not_found(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()
    from unittest.mock import AsyncMock, patch

    with patch("app.api.v1.imports.AccountRepository.get_by_id", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = None
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/{account_id}/fresh-start",
            data={"broker": "ibkr", "acknowledged": "true"},
            files={"file": ("test.xml", b"x")},
            headers=primary_user["headers"],
        )
    assert response.status_code == 404


async def test_fresh_start_import_error(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    from app.core.exceptions import ImportParseError

    override_dependency.fresh_start_import.side_effect = ImportParseError("test")
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()
    from unittest.mock import AsyncMock, patch

    class MockAccount:
        type = "ibkr"

    with patch("app.api.v1.imports.AccountRepository.get_by_id", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = MockAccount()
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/{account_id}/fresh-start",
            data={"broker": "ibkr", "acknowledged": "true"},
            files={"file": ("test.xml", b"x")},
            headers=primary_user["headers"],
        )
    assert response.status_code == 400


async def test_import_schwab_json_errors(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    from app.core.exceptions import ImportParseError

    override_dependency.import_trades.side_effect = ImportParseError("test")
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()
    from unittest.mock import AsyncMock, patch

    from app.schemas.account import AccountType

    class MockAccount:
        type = AccountType.SCHWAB

    with patch("app.api.v1.imports.AccountRepository.get_by_id", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = MockAccount()
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/schwab-json?account_id={account_id}", json={"data": {}}, headers=primary_user["headers"]
        )
    assert response.status_code == 400


async def test_suppress_raw_transaction_not_found(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    from app.core.exceptions import BrokerRawTransactionNotFoundError

    override_dependency.suppress_raw_transaction.side_effect = BrokerRawTransactionNotFoundError("test")
    portfolio_id = uuid.uuid4()
    response = await client.patch(
        f"/api/v1/portfolios/{portfolio_id}/imports/broker-raw-transactions/tx123/suppress", json={"reason": "test"}, headers=primary_user["headers"]
    )
    assert response.status_code == 404


async def test_flex_import_errors(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    from app.core.exceptions import RateLimitError

    override_dependency.fetch_flex_report.side_effect = RateLimitError("test", wait_seconds=10)
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()
    response = await client.post(
        f"/api/v1/portfolios/{portfolio_id}/imports/flex?account_id={account_id}", json={"query_id": "test", "token": "test"}, headers=primary_user["headers"]
    )
    assert response.status_code == 429


async def test_flex_import_transient_error_returns_503(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    """A transient Flex generation error must map to 503, not a plain 400.

    Regression guard for the retry-loop removal: this endpoint must not
    retry in-process — it should surface the transient error immediately
    as a retryable 503 so the caller decides when to try again.
    """
    from app.core.exceptions import FlexAPIError

    override_dependency.fetch_flex_report.side_effect = FlexAPIError(
        "Flex SendRequest failed: Statement could not be generated at this time. Please try again shortly."
    )
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()
    response = await client.post(
        f"/api/v1/portfolios/{portfolio_id}/imports/flex?account_id={account_id}", json={"query_id": "test", "token": "test"}, headers=primary_user["headers"]
    )
    assert response.status_code == 503
    assert "temporarily unavailable" in response.json()["detail"]


async def test_flex_import_connection_error_returns_503(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    """An unreachable IBKR is a temporary failure, not a bad request."""
    from app.core.exceptions import FlexConnectionError

    override_dependency.fetch_flex_report.side_effect = FlexConnectionError("IBKR could not be reached (ConnectError).")
    response = await client.post(
        f"/api/v1/portfolios/{uuid.uuid4()}/imports/flex?account_id={uuid.uuid4()}",
        json={"query_id": "test", "token": "test"},
        headers=primary_user["headers"],
    )
    assert response.status_code == 503
    assert "could not be reached" in response.json()["detail"]


async def test_flex_import_non_transient_error_returns_400(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    """A non-transient Flex error (e.g. bad query configuration) stays 400."""
    from app.core.exceptions import FlexAPIError

    override_dependency.fetch_flex_report.side_effect = FlexAPIError("Flex SendRequest failed: invalid query id")
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()
    response = await client.post(
        f"/api/v1/portfolios/{portfolio_id}/imports/flex?account_id={account_id}", json={"query_id": "test", "token": "test"}, headers=primary_user["headers"]
    )
    assert response.status_code == 400


async def test_upload_import_errors_extra(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    from unittest.mock import patch

    from app.core.exceptions import ImportParseError, UnsupportedBrokerError
    from app.services.brokers.contracts import BrokerType

    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()

    with patch("app.api.v1.imports._validate_account_import", return_value=BrokerType.IBKR):
        override_dependency.import_trades.side_effect = ImportParseError("bad parse")
        res1 = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/upload",
            data={"account_id": str(account_id)},
            files={"file": ("test.csv", b"a,b,c")},
            headers=primary_user["headers"],
        )
        assert res1.status_code == 400

        override_dependency.import_trades.side_effect = UnsupportedBrokerError("bad broker")
        res2 = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/upload",
            data={"account_id": str(account_id)},
            files={"file": ("test.csv", b"a,b,c")},
            headers=primary_user["headers"],
        )
        assert res2.status_code == 400


async def test_import_schwab_json_unhandled_exception(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    override_dependency.import_trades.side_effect = Exception("unexpected")
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()
    from unittest.mock import AsyncMock, patch

    class MockAccount:
        type = "schwab"

    with patch("app.api.v1.imports.AccountRepository.get_by_id", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = MockAccount()
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/schwab-json?account_id={account_id}", json={"data": {}}, headers=primary_user["headers"]
        )
    assert response.status_code == 400


async def test_import_schwab_json_validation_error(client: AsyncClient, primary_user: dict[str, Any], override_dependency):
    override_dependency.import_trades.side_effect = ValidationError.from_exception_data("error", [])
    portfolio_id = uuid.uuid4()
    account_id = uuid.uuid4()
    from unittest.mock import AsyncMock, patch

    class MockAccount:
        type = "schwab"

    with patch("app.api.v1.imports.AccountRepository.get_by_id", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = MockAccount()
        response = await client.post(
            f"/api/v1/portfolios/{portfolio_id}/imports/schwab-json?account_id={account_id}", json={"data": {}}, headers=primary_user["headers"]
        )
    assert response.status_code == 400
