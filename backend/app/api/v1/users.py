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

"""Route handlers for the ``/api/v1/users`` resource.

Provides the current-user profile endpoints (read, update, delete).
All endpoints require a valid Bearer token.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_session_with_rls
from app.core.exceptions import (
    AccountDeletionConfirmationError,
    AccountDeletionCredentialsError,
    UserAlreadyExistsError,
    UserNotFoundError,
)
from app.models.user import User
from app.schemas.common import ResponseEnvelope
from app.schemas.user import DeleteAccountRequest, UserRead, UserSettingsRead, UserSettingsUpdate, UserUpdate
from app.services.pat_service import PersonalAccessTokenService
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["users"])


def _get_forwarded_for(request: Request) -> str | None:
    """Return the originating client IP from ``X-Forwarded-For``, if present.

    Args:
        request: Incoming request.

    Returns:
        The first address in the header, or ``None``.
    """
    forwarded_for = request.headers.get("x-forwarded-for")
    if not forwarded_for:
        return None
    return forwarded_for.split(",")[0].strip()


def _get_service(
    session: Annotated[AsyncSession, Depends(get_session_with_rls)],
) -> UserService:
    """FastAPI dependency that constructs a :class:`UserService`.

    Args:
        session: Injected async database session.

    Returns:
        A :class:`UserService` bound to the current session.
    """
    return UserService(session)


@router.get(
    "/me",
    response_model=ResponseEnvelope[UserRead],
    summary="Get Current User Profile",
    description=("Return the profile of the currently authenticated user. Requires a valid ``Authorization: Bearer <token>`` header."),
    response_description=("The authenticated user's profile wrapped in a response envelope."),
    responses={
        200: {"description": "User profile returned successfully."},
        401: {"description": "Missing or invalid Bearer token."},
    },
)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> ResponseEnvelope[UserRead]:
    """Return the profile of the currently authenticated user.

    Reads the user ORM instance injected by the ``get_current_user``
    dependency and serialises it into a :class:`UserRead` DTO.

    Args:
        current_user: Injected authenticated user ORM instance.

    Returns:
        A :class:`ResponseEnvelope` containing the :class:`UserRead` DTO
        for the calling user.
    """
    return ResponseEnvelope[UserRead](data=UserRead.model_validate(current_user))


@router.patch(
    "/me",
    response_model=ResponseEnvelope[UserRead],
    summary="Update Current User Profile",
    description=(
        "Apply a partial update to the currently authenticated user's profile. "
        "Only fields present in the request body are modified; omitted fields "
        "retain their current values. "
        "Both ``username`` and ``email`` must remain unique across all users."
    ),
    response_description="The updated user profile wrapped in a response envelope.",
    responses={
        200: {"description": "Profile updated successfully."},
        401: {"description": "Missing or invalid Bearer token."},
        409: {"description": "The requested username or email is already taken."},
        422: {"description": "Request payload failed schema validation."},
    },
)
async def update_me(
    payload: UserUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[UserService, Depends(_get_service)],
) -> ResponseEnvelope[UserRead]:
    """Partially update the current user's profile.

    Only the fields present in the request body are written. Fields that are
    absent (or explicitly set to ``None``) are left unchanged.

    Args:
        payload: Partial update data (``username`` and/or ``email``).
        current_user: Injected authenticated user ORM instance.
        service: Injected user service.

    Returns:
        A :class:`ResponseEnvelope` containing the updated
        :class:`UserRead` DTO reflecting all applied changes.

    Raises:
        HTTPException: 409 if the username or email is already in use.
    """
    try:
        updated = await service.update_user(current_user, payload)
    except UserAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email address is already in use.",
        ) from exc
    return ResponseEnvelope[UserRead](data=updated)


@router.get(
    "/me/settings",
    response_model=ResponseEnvelope[UserSettingsRead],
    summary="Get User Settings",
    description=("Return the UI preferences of the currently authenticated user. Missing keys are returned with their default values."),
    response_description="The user's settings wrapped in a response envelope.",
    responses={
        200: {"description": "Settings returned successfully."},
        401: {"description": "Missing or invalid Bearer token."},
    },
)
async def get_settings(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[UserService, Depends(_get_service)],
) -> ResponseEnvelope[UserSettingsRead]:
    """Return the UI settings for the currently authenticated user.

    Args:
        current_user: Injected authenticated user ORM instance.
        service: Injected user service.

    Returns:
        A :class:`ResponseEnvelope` containing the :class:`UserSettingsRead`
        DTO with all settings keys populated (defaults for missing keys).
    """
    result = await service.get_settings(current_user.id)
    return ResponseEnvelope[UserSettingsRead](data=result)


@router.put(
    "/me/settings",
    response_model=ResponseEnvelope[UserSettingsRead],
    summary="Update User Settings",
    description=("Partially update the UI preferences of the currently authenticated user. Only fields present in the request body are modified."),
    response_description="The updated settings wrapped in a response envelope.",
    responses={
        200: {"description": "Settings updated successfully."},
        401: {"description": "Missing or invalid Bearer token."},
        422: {"description": "Request payload failed schema validation."},
    },
)
async def update_settings(
    payload: UserSettingsUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[UserService, Depends(_get_service)],
) -> ResponseEnvelope[UserSettingsRead]:
    """Update UI settings for the currently authenticated user.

    Args:
        payload: Partial settings update (``theme`` and/or ``default_date_range``).
        current_user: Injected authenticated user ORM instance.
        service: Injected user service.

    Returns:
        A :class:`ResponseEnvelope` containing the full updated
        :class:`UserSettingsRead` DTO.
    """
    result = await service.update_settings(current_user.id, payload)
    return ResponseEnvelope[UserSettingsRead](data=result)


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete Current User Account",
    description=(
        "Permanently delete the currently authenticated user's account and all "
        "associated data (portfolios, trading accounts, trades, notes, playbooks, "
        "check-ins, settings, API tokens and uploaded files). "
        "The request body confirms the intent: local accounts send their current "
        "``password``, OAuth accounts send their exact username as ``confirm``. "
        "A wrong password returns 403 (not 401) so the client does not mistake it "
        "for an expired session. "
        "**This operation is irreversible.** The ``refresh_token`` cookie is cleared "
        "and any existing access or refresh token is rejected afterwards."
    ),
    response_description="No content — the account and all associated data have been deleted.",
    responses={
        204: {"description": "User account and all associated data deleted."},
        401: {"description": "Missing or invalid Bearer token."},
        403: {"description": "Wrong or missing password (code ``INVALID_CREDENTIALS``)."},
        422: {"description": "Missing body, or typed username mismatch (code ``CONFIRMATION_MISMATCH``)."},
    },
)
async def delete_me(
    payload: DeleteAccountRequest,
    request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[UserService, Depends(_get_service)],
) -> None:
    """Delete the current user's account and all owned data.

    Args:
        payload: Confirmation payload (``password`` or ``confirm``).
        request: Incoming request, used for audit metadata.
        response: Response used to clear the refresh-token cookie.
        current_user: Injected authenticated user ORM instance.
        service: Injected user service.

    Raises:
        HTTPException: 403 if a local user's password is wrong or missing.
        HTTPException: 404 if the user is not found.
        HTTPException: 422 if an OAuth user's typed username does not match.
    """
    audit_context = PersonalAccessTokenService.build_audit_context(
        method=request.method,
        path=request.url.path,
        ip_address=request.client.host if request.client else None,
        forwarded_for=_get_forwarded_for(request),
        user_agent=request.headers.get("user-agent"),
    )
    try:
        await service.delete_user(current_user, payload, audit_context=audit_context)
    except AccountDeletionCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "INVALID_CREDENTIALS", "message": "Incorrect password."},
        ) from exc
    except AccountDeletionConfirmationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "CONFIRMATION_MISMATCH", "message": "Confirmation does not match your username."},
        ) from exc
    except UserNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        ) from exc
    # Same attributes as the cookie set at login/logout in app/api/v1/auth.py.
    response.delete_cookie(key="refresh_token", httponly=True, secure=True, samesite="strict", path="/")


delete_me.audit_metadata = {"skip_audit": True}  # type: ignore[attr-defined]
