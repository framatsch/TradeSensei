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

"""Pydantic schemas for personal access token APIs."""

import uuid
from typing import Annotated, Any

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app.core.token_permissions import DEFAULT_PERMISSIONS, PERMISSION_LABELS, TokenPermission, missing_requirement


def _check_permissions(permissions: list[TokenPermission]) -> list[TokenPermission]:
    """Refuse a changing permission without the reading one of its area, and drop duplicates."""
    missing = missing_requirement(set(permissions))
    if missing is not None:
        permission, needed = missing
        raise ValueError(f'"{PERMISSION_LABELS[permission]}" ({permission}) also needs "{PERMISSION_LABELS[needed]}" ({needed}).')
    return [permission for permission in TokenPermission if permission in permissions]


def _drop_duplicates(account_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    return list(dict.fromkeys(account_ids))


PermissionSet = Annotated[list[TokenPermission], Field(min_length=1), AfterValidator(_check_permissions)]
AccountLimit = Annotated[list[uuid.UUID], Field(min_length=1), AfterValidator(_drop_duplicates)]

_PERMISSIONS_DESCRIPTION = "What the token may do through MCP. A changing permission needs the reading one of its area."
_ACCOUNTS_DESCRIPTION = "Accounts the token is limited to, or null for all. Check-ins, playbooks and tags are not limited."


class PatGenerateRequest(BaseModel):
    """Request payload for creating a new personal access token."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Human-readable token name shown in settings.",
        examples=["Claude Desktop", "Cursor Local"],
    )
    expires_at: AwareDatetime | None = Field(
        default=None,
        description="Optional UTC expiration timestamp for the token.",
        examples=["2026-08-01T00:00:00Z", None],
    )
    scopes: PermissionSet = Field(
        default=list(DEFAULT_PERMISSIONS),
        description=f'{_PERMISSIONS_DESCRIPTION} Defaults to "Read only".',
        examples=[["reports:read"]],
    )
    account_ids: AccountLimit | None = Field(default=None, description=_ACCOUNTS_DESCRIPTION)


class PatUpdateRequest(BaseModel):
    """Request payload for changing a token. A field that is not sent stays as it is."""

    name: str | None = Field(default=None, min_length=1, max_length=255, description="New token name. Null is refused.")
    scopes: PermissionSet | None = Field(default=None, description=f"{_PERMISSIONS_DESCRIPTION} Null is refused.")
    account_ids: AccountLimit | None = Field(
        default=None,
        description=f"{_ACCOUNTS_DESCRIPTION} Null must be sent explicitly to remove the limit.",
    )

    @field_validator("name", "scopes", mode="before")
    @classmethod
    def refuse_null(cls, value: Any) -> Any:  # raw input before validation, so of any type
        """Tell a field sent as null apart from one that was not sent."""
        if value is None:
            raise ValueError("must not be null")
        return value


class PatRead(BaseModel):
    """Response payload for listing personal access tokens."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(..., description="Unique token identifier.")
    name: str = Field(..., description="User-defined token name.")
    created_at: AwareDatetime = Field(..., description="UTC token creation timestamp.")
    expires_at: AwareDatetime | None = Field(..., description="UTC token expiry timestamp, or null if no expiry.")
    is_revoked: bool = Field(..., description="Whether the token has been revoked.")
    last_used_at: AwareDatetime | None = Field(..., description="UTC timestamp of last successful use, if any.")
    scopes: list[TokenPermission] = Field(..., description="What the token may do through MCP.")
    account_ids: list[uuid.UUID] | None = Field(
        ...,
        description="Accounts the token is limited to, or null for all. Deleted accounts stay in the list.",
    )


class PatGenerateResponse(PatRead):
    """Response payload returned once when a token is created."""

    token: str = Field(
        ...,
        description=("Plaintext token shown exactly once. It is never returned again after creation."),
    )
