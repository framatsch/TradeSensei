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

"""Input schemas of the trade editing MCP tools."""

import uuid
from decimal import Decimal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

LEG_FIELDS = ("price", "quantity", "commission", "executed_at", "pnl")
"""Fields of a leg that ``edit_trade_leg`` can change."""


class _ToolParams(BaseModel):
    # A misspelled field must not be ignored when it changes money values.
    model_config = ConfigDict(extra="forbid")


class GetTradeLegsParams(_ToolParams):
    trade_id: uuid.UUID


class ClosingPrice(_ToolParams):
    contract: str = Field(min_length=1)
    price: Decimal = Field(ge=0, max_digits=18, decimal_places=8)
    commission: Decimal = Field(default=Decimal(0), ge=0, max_digits=18, decimal_places=8)


class CloseTradeParams(_ToolParams):
    trade_id: uuid.UUID
    closing_trade_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    prices: list[ClosingPrice] = Field(default_factory=list, max_length=50)
    closed_at: AwareDatetime | None = None
    confirm: str | None = None

    @model_validator(mode="after")
    def validate_combination(self) -> "CloseTradeParams":
        if self.prices and self.closed_at is None:
            raise ValueError("closed_at is required when a price is given")
        if len(set(self.closing_trade_ids)) != len(self.closing_trade_ids):
            raise ValueError("closing_trade_ids contains the same trade twice")
        if self.trade_id in self.closing_trade_ids:
            raise ValueError("closing_trade_ids must not contain the trade itself")
        contracts = [item.contract for item in self.prices]
        if len(set(contracts)) != len(contracts):
            raise ValueError("prices contains the same contract twice")
        return self


class EditTradeLegParams(_ToolParams):
    leg_id: uuid.UUID
    price: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=8)
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=8)
    commission: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=8)
    executed_at: AwareDatetime | None = None
    pnl: Decimal | None = Field(default=None, max_digits=18, decimal_places=8)
    confirm: str | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> "EditTradeLegParams":
        if all(getattr(self, name) is None for name in LEG_FIELDS):
            raise ValueError(f"at least one of {', '.join(LEG_FIELDS)} is required")
        return self
