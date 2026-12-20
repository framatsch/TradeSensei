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

"""Route handlers for the ``/api/v1/accounts`` resource.

Provides full CRUD on trading accounts, scoped to the authenticated user.
All endpoints require a valid Bearer token.
"""

import uuid
from typing import Annotated, Any, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_portfolio_owner
from app.core.deps import get_current_user, get_session_with_rls
from app.core.exceptions import (
    AccountLinkConflictError,
    AccountNotFoundError,
    BrokerReauthorizationRequiredError,
    ConfigurationError,
    SchwabRequestRejectedError,
    UpstreamServiceUnavailableError,
)
from app.models.user import User
from app.schemas.account import (
    AccountCreate,
    AccountCredentialsRead,
    AccountMetrics,
    AccountRead,
    AccountUpdate,
)
from app.schemas.broker import BrokerConnectionTestRequest, BrokerConnectionTestResult
from app.schemas.common import CursorPage, ResponseEnvelope
from app.schemas.imports import ClearTradesResult
from app.schemas.snaptrade import (
    SnapTradeCredentialSource,
    SnapTradeCredentialsRequest,
    SnapTradeLinkRequest,
    SnapTradePortalUrlRequest,
    SnapTradePortalUrlResponse,
    SnapTradeSubAccount,
)
from app.services.account_service import AccountService
from app.services.broker_service import BrokerService
from app.services.snaptrade_link_service import SnapTradeLinkService

router = APIRouter(
    prefix="/portfolios/{portfolio_id}/accounts",
    tags=["accounts"],
    dependencies=[Depends(require_portfolio_owner)],
)


def _get_service(
    session: Annotated[AsyncSession, Depends(get_session_with_rls)],
) -> AccountService:
    """FastAPI dependency that constructs an :class:`AccountService`.

    Args:
        session: Injected async database session.

    Returns:
        An :class:`AccountService` bound to the current session.
    """
    return AccountService(session)


def _get_broker_service(
    session: Annotated[AsyncSession, Depends(get_session_with_rls)],
) -> BrokerService:
    return BrokerService(session)


@router.get(
    "",
    response_model=ResponseEnvelope[CursorPage[AccountRead]],
    summary="List Trading Accounts",
    description=(
        "Return a cursor-paginated list of all trading accounts owned by the "
        "currently authenticated user, ordered by creation date descending. "
        "Accounts belonging to other users are never included in the response."
    ),
    response_description=("A paginated list of accounts wrapped in a response envelope, with a ``next_cursor`` token when further pages exist."),
    responses={
        200: {"description": "Account list returned successfully."},
        401: {"description": "Missing or invalid Bearer token."},
    },
)
async def list_accounts(
    portfolio_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AccountService, Depends(_get_service)],
) -> ResponseEnvelope[CursorPage[AccountRead]]:
    """Return all accounts for the authenticated user.

    Fetches every trading account scoped to the calling user's ID and
    wraps the results in a :class:`CursorPage`. Currently returns all
    accounts in a single page; cursor-based filtering will be wired in a
    future iteration.

    Args:
        current_user: Injected authenticated user ORM instance.
        service: Injected account service.

    Returns:
        A :class:`ResponseEnvelope` wrapping a :class:`CursorPage` of
        :class:`AccountRead` DTOs.
    """
    page = await service.list_accounts(current_user.id, portfolio_id)
    return ResponseEnvelope[CursorPage[AccountRead]](data=page)


def _get_snaptrade_service(
    session: Annotated[AsyncSession, Depends(get_session_with_rls)],
) -> SnapTradeLinkService:
    """FastAPI dependency that constructs a :class:`SnapTradeLinkService`."""
    return SnapTradeLinkService(session)


_NOT_FOUND = {"description": "Account not found (or owned by another user)."}
_SNAPTRADE_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"description": "Missing or invalid Bearer token."},
    404: _NOT_FOUND,
    409: {"description": "Reauthorization required, or the link would violate the 1:1 rule."},
    422: {"description": "Not a SnapTrade account, or the request failed validation."},
    503: {"description": "SnapTrade is rate limiting or unavailable."},
}


def _raise_snaptrade_error(exc: Exception) -> NoReturn:
    """Translate SnapTrade service errors into HTTP responses."""
    if isinstance(exc, AccountNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, AccountLinkConflictError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if isinstance(exc, BrokerReauthorizationRequiredError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": exc.code, "message": str(exc), "authorization_id": exc.authorization_id},
        ) from exc
    if isinstance(exc, UpstreamServiceUnavailableError):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    if isinstance(exc, ConfigurationError):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    raise exc


@router.get(
    "/snaptrade/credential-sources",
    response_model=ResponseEnvelope[list[SnapTradeCredentialSource]],
    summary="List Reusable SnapTrade Credential Sources",
    description=("Return the caller's own SnapTrade accounts (all portfolios) with complete stored credentials. The consumer key is never returned."),
    response_description="Credential sources wrapped in a response envelope.",
    responses={401: _SNAPTRADE_ERRORS[401]},
)
async def list_snaptrade_credential_sources(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SnapTradeLinkService, Depends(_get_snaptrade_service)],
) -> ResponseEnvelope[list[SnapTradeCredentialSource]]:
    """List owned SnapTrade accounts whose key can be reused."""
    return ResponseEnvelope[list[SnapTradeCredentialSource]](data=await service.list_credential_sources(current_user.id))


@router.post(
    "/snaptrade/sub-accounts",
    response_model=ResponseEnvelope[list[SnapTradeSubAccount]],
    summary="List SnapTrade Sub-Accounts",
    description=(
        "Discover the brokerage sub-accounts visible to a SnapTrade Personal key, including which of the caller's "
        "own accounts they are already linked to. Credentials come from the body, else from the stored account."
    ),
    response_description="Sub-accounts wrapped in a response envelope.",
    responses=_SNAPTRADE_ERRORS,
)
async def list_snaptrade_sub_accounts(
    payload: SnapTradeCredentialsRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SnapTradeLinkService, Depends(_get_snaptrade_service)],
) -> ResponseEnvelope[list[SnapTradeSubAccount]]:
    """List SnapTrade sub-accounts for the supplied or stored credentials."""
    try:
        data = await service.list_sub_accounts(current_user.id, payload)
    except (AccountNotFoundError, ConfigurationError) as exc:
        _raise_snaptrade_error(exc)
    return ResponseEnvelope[list[SnapTradeSubAccount]](data=data)


@router.post(
    "/snaptrade/portal-url",
    response_model=ResponseEnvelope[SnapTradePortalUrlResponse],
    summary="Create a SnapTrade Connection Portal URL",
    description="Return a Connection Portal URL (valid for about five minutes) to connect or reconnect a brokerage.",
    response_description="Portal URL wrapped in a response envelope.",
    responses=_SNAPTRADE_ERRORS,
)
async def create_snaptrade_portal_url(
    payload: SnapTradePortalUrlRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SnapTradeLinkService, Depends(_get_snaptrade_service)],
) -> ResponseEnvelope[SnapTradePortalUrlResponse]:
    """Create a Connection Portal URL."""
    try:
        data = await service.portal_url(current_user.id, payload)
    except (AccountNotFoundError, ConfigurationError) as exc:
        _raise_snaptrade_error(exc)
    return ResponseEnvelope[SnapTradePortalUrlResponse](data=data)


@router.put(
    "/{account_id}/snaptrade-link",
    response_model=ResponseEnvelope[AccountRead],
    summary="Link a SnapTrade Sub-Account",
    description=(
        "Link the account to one SnapTrade sub-account (strictly 1:1). Switching to a different sub-account is rejected once the account holds trades."
    ),
    response_description="The updated account wrapped in a response envelope.",
    responses=_SNAPTRADE_ERRORS,
)
async def link_snaptrade_account(
    portfolio_id: uuid.UUID,
    account_id: uuid.UUID,
    payload: SnapTradeLinkRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SnapTradeLinkService, Depends(_get_snaptrade_service)],
) -> ResponseEnvelope[AccountRead]:
    """Link the account to a SnapTrade sub-account."""
    try:
        account = await service.link(account_id, current_user.id, portfolio_id, payload.snaptrade_account_id)
    except (AccountNotFoundError, AccountLinkConflictError, ConfigurationError) as exc:
        _raise_snaptrade_error(exc)
    return ResponseEnvelope[AccountRead](data=account)


@router.delete(
    "/{account_id}/snaptrade-link",
    response_model=ResponseEnvelope[AccountRead],
    summary="Unlink a SnapTrade Sub-Account",
    description="Remove the active link. Trades, journal entries and credentials are kept.",
    response_description="The updated account wrapped in a response envelope.",
    responses=_SNAPTRADE_ERRORS,
)
async def unlink_snaptrade_account(
    portfolio_id: uuid.UUID,
    account_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SnapTradeLinkService, Depends(_get_snaptrade_service)],
) -> ResponseEnvelope[AccountRead]:
    """Unlink the account from its SnapTrade sub-account."""
    try:
        account = await service.unlink(account_id, current_user.id, portfolio_id)
    except (AccountNotFoundError, ConfigurationError) as exc:
        _raise_snaptrade_error(exc)
    return ResponseEnvelope[AccountRead](data=account)


@router.post(
    "/test-connection",
    response_model=ResponseEnvelope[BrokerConnectionTestResult],
    summary="Test Broker API Connection",
    description=("Validate supplied (or stored) broker credentials for IBKR, Schwab or SnapTrade without creating or updating an account."),
    response_description="Credential validation result wrapped in a response envelope.",
    responses={
        200: {"description": "Connection test succeeded."},
        400: {
            "description": (
                "Credential validation failed. When Schwab rejects the call made with a token-service token "
                "(HTTP 401/403), `detail` is `{code: SCHWAB_REQUEST_REJECTED, message, status_code, app_id, source}`."
            )
        },
        401: {"description": "Missing or invalid Bearer token."},
        404: {"description": "Account not found when account_id is provided."},
        409: {
            "description": (
                "SnapTrade brokerage authorization expired or disabled, or a Schwab account with token source 'remote' "
                "needs re-authorization at the token service (`detail.code` `SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED`)."
            )
        },
        422: {"description": "Request payload failed schema validation."},
        503: {"description": "Upstream broker API or token service is rate limiting or unavailable."},
    },
)
async def test_connection(
    portfolio_id: uuid.UUID,
    payload: BrokerConnectionTestRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    broker_service: Annotated[BrokerService, Depends(_get_broker_service)],
) -> ResponseEnvelope[BrokerConnectionTestResult]:
    """Validate broker credentials for the current user and portfolio."""
    try:
        result = await broker_service.test_connection(
            payload=payload,
            user_id=current_user.id,
            portfolio_id=portfolio_id,
        )
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.") from exc
    except UpstreamServiceUnavailableError as exc:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc), headers=headers) from exc
    except BrokerReauthorizationRequiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": exc.code, "message": str(exc), "authorization_id": exc.authorization_id},
        ) from exc
    except SchwabRequestRejectedError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": exc.code, "message": str(exc), "status_code": exc.status_code, "app_id": exc.app_id, "source": exc.source},
        ) from exc
    except ConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ResponseEnvelope[BrokerConnectionTestResult](data=result)


@router.post(
    "",
    response_model=ResponseEnvelope[AccountRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create a Trading Account",
    description=(
        "Create a new trading account owned by the currently authenticated user. "
        "Each account tracks trades under a single broker and currency. "
        "A user may have multiple accounts (e.g. one per broker or strategy)."
    ),
    response_description="The newly created account wrapped in a response envelope.",
    responses={
        201: {"description": "Account created successfully."},
        401: {"description": "Missing or invalid Bearer token."},
        422: {"description": "Request payload failed schema validation."},
    },
)
async def create_account(
    portfolio_id: uuid.UUID,
    payload: AccountCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AccountService, Depends(_get_service)],
) -> ResponseEnvelope[AccountRead]:
    """Create a new trading account for the authenticated user.

    The account is automatically scoped to the calling user's ID; callers
    cannot create accounts on behalf of other users.

    Args:
        payload: Validated account creation data (name, broker, currency).
        current_user: Injected authenticated user ORM instance.
        service: Injected account service.

    Returns:
        A :class:`ResponseEnvelope` containing the created
        :class:`AccountRead` DTO.
    """
    account_payload = payload.model_copy(update={"portfolio_id": portfolio_id})
    try:
        account = await service.create_account(account_payload, current_user.id)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.") from exc
    except ConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return ResponseEnvelope[AccountRead](data=account)


@router.get(
    "/{account_id}/credentials",
    response_model=ResponseEnvelope[AccountCredentialsRead],
    summary="Get Account Credentials",
    description=("Return decrypted broker credentials for an account owned by the authenticated user."),
    response_description="Plaintext credentials wrapped in a response envelope.",
    responses={
        200: {"description": "Credentials returned successfully."},
        401: {"description": "Missing or invalid Bearer token."},
        404: {"description": "Account not found (or owned by another user)."},
    },
)
async def get_account_credentials(
    portfolio_id: uuid.UUID,
    account_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AccountService, Depends(_get_service)],
) -> ResponseEnvelope[AccountCredentialsRead]:
    """Return decrypted account credentials for the authenticated owner."""
    try:
        credentials = await service.get_account_credentials(
            account_id=account_id,
            user_id=current_user.id,
            portfolio_id=portfolio_id,
        )
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.") from exc
    return ResponseEnvelope[AccountCredentialsRead](data=credentials)


@router.get(
    "/{account_id}",
    response_model=ResponseEnvelope[AccountRead],
    summary="Get a Trading Account",
    description=(
        "Retrieve the full details of a specific trading account by its UUID. "
        "Enforces ownership — returns 404 if the account does not exist **or** "
        "belongs to a different user, so as not to leak account IDs."
    ),
    response_description="The requested account wrapped in a response envelope.",
    responses={
        200: {"description": "Account found and returned."},
        401: {"description": "Missing or invalid Bearer token."},
        404: {"description": "Account not found (or owned by another user)."},
        422: {"description": "The supplied ``account_id`` is not a valid UUID."},
    },
)
async def get_account(
    portfolio_id: uuid.UUID,
    account_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AccountService, Depends(_get_service)],
) -> ResponseEnvelope[AccountRead]:
    """Retrieve a single account owned by the authenticated user.

    The service layer enforces user scoping — an ``AccountNotFoundError`` is
    raised (and translated to HTTP 404) if the account does not exist or
    belongs to a different user.

    Args:
        account_id: UUID path parameter identifying the account.
        current_user: Injected authenticated user ORM instance.
        service: Injected account service.

    Returns:
        A :class:`ResponseEnvelope` containing the :class:`AccountRead` DTO.

    Raises:
        HTTPException: 404 if the account is not found for this user.
    """
    try:
        account = await service.get_account(account_id, current_user.id, portfolio_id)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.") from exc
    return ResponseEnvelope[AccountRead](data=account)


@router.patch(
    "/{account_id}",
    response_model=ResponseEnvelope[AccountRead],
    summary="Update a Trading Account",
    description=(
        "Apply a partial update to a trading account owned by the authenticated "
        "user. Only fields present in the request body are modified; omitted "
        "fields retain their current values. "
        "Returns 404 if the account does not exist or belongs to a different user."
    ),
    response_description=("The account after applying the partial update, wrapped in a response envelope."),
    responses={
        200: {"description": "Account updated successfully."},
        401: {"description": "Missing or invalid Bearer token."},
        404: {"description": "Account not found (or owned by another user)."},
        422: {"description": "Request payload failed schema validation."},
    },
)
async def update_account(
    portfolio_id: uuid.UUID,
    account_id: uuid.UUID,
    payload: AccountUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AccountService, Depends(_get_service)],
) -> ResponseEnvelope[AccountRead]:
    """Partially update a trading account owned by the authenticated user.

    Only the fields present in the request body are written. Fields that
    are absent (or explicitly ``None``) are not changed. Ownership is
    enforced — accounts belonging to other users raise HTTP 404.

    Args:
        account_id: UUID path parameter identifying the account.
        payload: Partial update data (name, broker, currency, is_active).
        current_user: Injected authenticated user ORM instance.
        service: Injected account service.

    Returns:
        A :class:`ResponseEnvelope` containing the updated
        :class:`AccountRead` DTO.

    Raises:
        HTTPException: 404 if the account is not found for this user.
    """
    try:
        account = await service.update_account(
            account_id,
            payload,
            current_user.id,
            portfolio_id,
        )
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.") from exc
    except ConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return ResponseEnvelope[AccountRead](data=account)


@router.delete(
    "/{account_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a Trading Account",
    description=(
        "Permanently delete a trading account and all its associated trades. "
        "**This operation is irreversible.** "
        "Returns 404 if the account does not exist or belongs to a different "
        "user, so as not to leak account IDs."
    ),
    response_description="No content — the account and its trades have been deleted.",
    responses={
        204: {"description": "Account and associated trades deleted."},
        401: {"description": "Missing or invalid Bearer token."},
        404: {"description": "Account not found (or owned by another user)."},
        422: {"description": "The supplied ``account_id`` is not a valid UUID."},
    },
)
async def delete_account(
    portfolio_id: uuid.UUID,
    account_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AccountService, Depends(_get_service)],
) -> None:
    """Delete a trading account owned by the authenticated user.

    Cascades the deletion to all trades associated with the account.
    Ownership is enforced — accounts belonging to other users raise
    HTTP 404 rather than HTTP 403, to avoid leaking account IDs.

    Args:
        account_id: UUID path parameter identifying the account.
        current_user: Injected authenticated user ORM instance.
        service: Injected account service.

    Raises:
        HTTPException: 404 if the account is not found for this user.
    """
    try:
        await service.delete_account(account_id, current_user.id, portfolio_id)
    except AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Account not found.",
        ) from exc


@router.delete(
    "/{account_id}/trades",
    response_model=ResponseEnvelope[ClearTradesResult],
    summary="Clear all trades for an account",
    description=(
        "Destructive operation — permanently deletes all trades, executions, "
        "and broker raw transactions for the specified account, while keeping "
        "the account itself. Set `acknowledged=true` to confirm."
    ),
    response_description="Deletion counts wrapped in a response envelope.",
    responses={
        200: {"description": "Account trade data cleared successfully."},
        400: {"description": "Acknowledgement flag is missing or false."},
        401: {"description": "Missing or invalid Bearer token."},
        404: {"description": "Account not found (or owned by another user)."},
    },
)
async def clear_account_trades(
    portfolio_id: uuid.UUID,
    account_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AccountService, Depends(_get_service)],
    acknowledged: Annotated[
        bool,
        Query(description="Must be true to confirm permanent deletion of all account trade data."),
    ] = False,
) -> ResponseEnvelope[ClearTradesResult]:
    """Delete all account trade data while preserving the account row."""
    if not acknowledged:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please set acknowledged=true to confirm this destructive action.",
        )

    try:
        result = await service.clear_account_trades(
            account_id=account_id,
            user_id=current_user.id,
            portfolio_id=portfolio_id,
        )
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.") from exc

    return ResponseEnvelope[ClearTradesResult](data=result)


clear_account_trades.audit_metadata = {"skip_audit": True}  # type: ignore[attr-defined]


@router.get(
    "/{account_id}/metrics",
    response_model=ResponseEnvelope[AccountMetrics],
    summary="Get Account Cash Metrics",
    description=("Calculate and return aggregate cash metrics (e.g. total dividends and withholding tax) for the specified account."),
    response_description="Aggregate metrics wrapped in a response envelope.",
    responses={
        200: {"description": "Metrics calculated successfully."},
        401: {"description": "Missing or invalid Bearer token."},
        404: {"description": "Account not found (or owned by another user)."},
    },
)
async def get_account_metrics(
    portfolio_id: uuid.UUID,
    account_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AccountService, Depends(_get_service)],
) -> ResponseEnvelope[AccountMetrics]:
    """Retrieve aggregate cash metrics for the account.

    Args:
        account_id: UUID of the account.
        current_user: Authenticated user.
        service: Account service.

    Returns:
        ResponseEnvelope containing an AccountMetrics DTO.
    """
    try:
        metrics = await service.get_metrics(account_id, current_user.id, portfolio_id)
        return ResponseEnvelope[AccountMetrics](data=metrics)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.") from exc
