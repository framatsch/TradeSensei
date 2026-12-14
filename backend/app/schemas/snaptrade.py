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


"""Pydantic DTOs for the SnapTrade account-link endpoints."""

import uuid

from pydantic import BaseModel, Field


class SnapTradeLinkInfo(BaseModel):
    """Non-secret link metadata of a SnapTrade account.

    Attributes:
        snaptrade_account_id: Linked SnapTrade sub-account ID.
        authorization_id: SnapTrade brokerage connection ID (used to reconnect).
        institution_name: Display name of the brokerage, if known.
    """

    snaptrade_account_id: str = Field(..., description="Linked SnapTrade sub-account ID.")
    authorization_id: str = Field(..., description="SnapTrade brokerage connection (authorization) ID.")
    institution_name: str | None = Field(default=None, description="Brokerage display name.")


class SnapTradeCredentialSource(BaseModel):
    """An owned SnapTrade account whose stored key can be reused.

    The consumer key is never included.
    """

    account_id: uuid.UUID = Field(..., description="Account that stores the credentials.")
    account_name: str = Field(..., description="Account label.")
    portfolio_id: uuid.UUID = Field(..., description="Portfolio containing the account.")
    portfolio_name: str = Field(..., description="Portfolio name.")
    client_id: str = Field(..., description="Stored SnapTrade client ID.")
    is_active: bool = Field(..., description="Whether the account is active.")


class SnapTradeCredentialsRequest(BaseModel):
    """Credentials for SnapTrade discovery calls: supplied values win, else ``account_id`` is used."""

    properties: dict[str, str] | None = Field(
        default=None,
        description="Plaintext snaptrade_client_id / snaptrade_consumer_key. Blank values are ignored.",
    )
    account_id: uuid.UUID | None = Field(default=None, description="Owned SnapTrade account whose stored credentials are used.")


class SnapTradePortalUrlRequest(SnapTradeCredentialsRequest):
    """Request for a Connection Portal URL."""

    reconnect_authorization_id: str | None = Field(default=None, description="Authorization to reconnect instead of creating a new connection.")


class SnapTradePortalUrlResponse(BaseModel):
    """Connection Portal URL (valid for about five minutes)."""

    redirect_uri: str = Field(..., description="Connection Portal URL.")


class SnapTradeSubAccount(BaseModel):
    """A SnapTrade sub-account with its link state inside TradeSensei."""

    snaptrade_account_id: str
    authorization_id: str | None = None
    institution_name: str | None = None
    name: str | None = None
    number_masked: str | None = None
    authorization_disabled: bool = False
    linked_account_id: uuid.UUID | None = Field(default=None, description="Own account this sub-account is linked to, if any.")
    linked_account_name: str | None = None
    linked_portfolio_name: str | None = None


class SnapTradeLinkRequest(BaseModel):
    """Body of ``PUT .../snaptrade-link``."""

    snaptrade_account_id: str = Field(..., min_length=1, max_length=200, description="SnapTrade sub-account to link.")
