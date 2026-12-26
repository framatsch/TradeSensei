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

"""Route handlers for user settings management endpoints."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_session_with_rls
from app.core.exceptions import AccountNotFoundError, PersonalAccessTokenInactiveError, PersonalAccessTokenNotFoundError
from app.models.user import User
from app.schemas.common import ResponseEnvelope
from app.schemas.pat import PatGenerateRequest, PatGenerateResponse, PatRead, PatUpdateRequest
from app.services.pat_service import PersonalAccessTokenService

router = APIRouter(prefix="/settings", tags=["settings"])


def _get_service(
    session: Annotated[AsyncSession, Depends(get_session_with_rls)],
) -> PersonalAccessTokenService:
    return PersonalAccessTokenService(session)


def _get_forwarded_for(request: Request) -> str | None:
    forwarded_for = request.headers.get("x-forwarded-for")
    if not forwarded_for:
        return None
    return forwarded_for.split(",")[0].strip()


@router.post(
    "/tokens",
    response_model=ResponseEnvelope[PatGenerateResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Generate Personal Access Token",
)
async def create_token(
    payload: PatGenerateRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PersonalAccessTokenService, Depends(_get_service)],
) -> ResponseEnvelope[PatGenerateResponse]:
    if payload.expires_at is not None and payload.expires_at <= datetime.now(UTC):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="expires_at must be in the future.",
        )

    audit_context = service.build_audit_context(
        method=request.method,
        path=request.url.path,
        ip_address=request.client.host if request.client else None,
        forwarded_for=_get_forwarded_for(request),
        user_agent=request.headers.get("user-agent"),
    )
    try:
        token, plain_text = await service.create_token(
            user_id=current_user.id,
            user_email=current_user.email,
            name=payload.name,
            expires_at=payload.expires_at,
            audit_context=audit_context,
            scopes=payload.scopes,
            account_ids=payload.account_ids,
        )
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    return ResponseEnvelope[PatGenerateResponse](data=PatGenerateResponse(**PatRead.model_validate(token).model_dump(), token=plain_text))


@router.get(
    "/tokens",
    response_model=ResponseEnvelope[list[PatRead]],
    summary="List Personal Access Tokens",
)
async def list_tokens(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PersonalAccessTokenService, Depends(_get_service)],
) -> ResponseEnvelope[list[PatRead]]:
    tokens = await service.list_tokens(user_id=current_user.id)
    return ResponseEnvelope[list[PatRead]](data=[PatRead.model_validate(token) for token in tokens])


@router.patch(
    "/tokens/{token_id}",
    response_model=ResponseEnvelope[PatRead],
    summary="Change Personal Access Token",
    description="Changes name, permissions and accounts of an active token. The token value and its expiry stay the same.",
    responses={
        404: {"description": "Token not found (or owned by another user)."},
        409: {"description": "Token is revoked or expired."},
    },
)
async def update_token(
    token_id: uuid.UUID,
    payload: PatUpdateRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PersonalAccessTokenService, Depends(_get_service)],
) -> ResponseEnvelope[PatRead]:
    audit_context = service.build_audit_context(
        method=request.method,
        path=request.url.path,
        ip_address=request.client.host if request.client else None,
        forwarded_for=_get_forwarded_for(request),
        user_agent=request.headers.get("user-agent"),
    )
    try:
        token = await service.update_token(
            user_id=current_user.id,
            user_email=current_user.email,
            token_id=token_id,
            changes=payload,
            audit_context=audit_context,
        )
    except PersonalAccessTokenNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PersonalAccessTokenInactiveError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return ResponseEnvelope[PatRead](data=PatRead.model_validate(token))


@router.delete(
    "/tokens/{token_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke Personal Access Token",
)
async def revoke_token(
    token_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PersonalAccessTokenService, Depends(_get_service)],
) -> None:
    audit_context = service.build_audit_context(
        method=request.method,
        path=request.url.path,
        ip_address=request.client.host if request.client else None,
        forwarded_for=_get_forwarded_for(request),
        user_agent=request.headers.get("user-agent"),
    )
    try:
        await service.revoke_token(
            user_id=current_user.id,
            user_email=current_user.email,
            token_id=token_id,
            audit_context=audit_context,
        )
    except PersonalAccessTokenNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
