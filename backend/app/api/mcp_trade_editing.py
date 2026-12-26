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

"""MCP tools that return the legs of a trade and change trades.

Their results must not depend on the account limit of the token, for example
when a leg has no account. They check every id given by the client against the
limit first, and then work without it.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.mcp_hints import CHANGES, READ_ONLY
from app.core.account_limit import account_limit_lifted
from app.core.exceptions import ExecutionNotFoundError, TradeNotFoundError
from app.core.token_permissions import TokenPermission
from app.models.pat import PersonalAccessToken
from app.schemas.trade_edit import CloseTradeParams, EditTradeLegParams, GetTradeLegsParams
from app.services.trade_edit_service import TradeEditService


async def _handle_get_trade_legs(user_id: uuid.UUID, db: AsyncSession, arguments: dict[str, Any]) -> dict[str, Any]:
    params = GetTradeLegsParams.model_validate(arguments)
    service = TradeEditService(db)
    try:
        await service.check_trades([params.trade_id], user_id)
        with account_limit_lifted(db):
            return await service.get_trade_legs(params.trade_id, user_id)
    except TradeNotFoundError as exc:
        raise ValueError(str(exc)) from exc


async def _handle_close_trade(user_id: uuid.UUID, db: AsyncSession, arguments: dict[str, Any], token: PersonalAccessToken) -> dict[str, Any]:
    params = CloseTradeParams.model_validate(arguments)
    service = TradeEditService(db)
    try:
        await service.check_trades([params.trade_id, *params.closing_trade_ids], user_id)
        with account_limit_lifted(db):
            return await service.close_trade(params, user_id, token.id)
    except TradeNotFoundError as exc:
        raise ValueError(str(exc)) from exc


async def _handle_edit_trade_leg(user_id: uuid.UUID, db: AsyncSession, arguments: dict[str, Any], token: PersonalAccessToken) -> dict[str, Any]:
    params = EditTradeLegParams.model_validate(arguments)
    service = TradeEditService(db)
    try:
        await service.check_leg(params.leg_id, user_id)
        with account_limit_lifted(db):
            return await service.edit_trade_leg(params, user_id, token.id)
    except (ExecutionNotFoundError, TradeNotFoundError) as exc:
        raise ValueError(str(exc)) from exc


_CONFIRM_SCHEMA: dict[str, Any] = {
    "type": "string",
    "description": "Leave out for a preview that stores nothing. To store it, repeat the same call with the confirm code of the preview.",
}

_PREVIEW_NOTE = (
    "Without confirm it stores nothing and returns the trade before and after, warnings, and a confirm code. "
    "Show the preview to the user before you repeat the call with the code."
)

TRADE_EDITING_TOOLS: dict[str, dict[str, Any]] = {
    "get_trade_legs": {
        "description": (
            "Return a trade with its legs, the contracts that are still open, and executions of the same contracts that belong to no trade. "
            "Call it before close_trade or edit_trade_leg: it returns the contract keys and leg ids these need. "
            "not_closable_reason states why close_trade would refuse the trade, or is null."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"trade_id": {"type": "string", "format": "uuid"}},
            "required": ["trade_id"],
        },
        "handler": _handle_get_trade_legs,
        "permission": TokenPermission.TRADES_READ,
        "annotations": READ_ONLY,
    },
    "close_trade": {
        "description": (
            "Close a trade in the journal, for example a spread whose short leg was bought back while the worthless long leg stays open at the "
            "broker. It places no order. Takes in separately imported closing trades and adds a closing leg for each contract that is still "
            "open, at the price given for it (0 for a worthless one). " + _PREVIEW_NOTE
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "trade_id": {"type": "string", "format": "uuid"},
                "closing_trade_ids": {
                    "type": "array",
                    "items": {"type": "string", "format": "uuid"},
                    "maxItems": 20,
                    "description": (
                        "Trades that only hold closing legs of this trade, for example an imported buyback. Their legs move into the trade "
                        "with the price, commission and P&L of the broker, and they are deleted."
                    ),
                },
                "prices": {
                    "type": "array",
                    "maxItems": 50,
                    "description": "One entry for each contract that is still open after taking in closing_trade_ids.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "contract": {"type": "string", "description": "Contract key from open_contracts of get_trade_legs."},
                            "price": {"type": "number", "minimum": 0, "description": "Closing price per unit, 0 for a worthless contract."},
                            "commission": {"type": "number", "minimum": 0, "description": "Commission for closing this contract. Default 0."},
                        },
                        "required": ["contract", "price"],
                    },
                },
                "closed_at": {
                    "type": "string",
                    "format": "date-time",
                    "description": "Closing time with time zone. Required if prices are given.",
                },
                "confirm": _CONFIRM_SCHEMA,
            },
            "required": ["trade_id"],
        },
        "handler": _handle_close_trade,
        "permission": TokenPermission.TRADES_EDIT,
        "annotations": CHANGES,
        "needs_token": True,
    },
    "edit_trade_leg": {
        "description": (
            "Correct price, quantity, commission, time or P&L of one leg and recompute its trade. Later imports do not overwrite the correction. "
            + _PREVIEW_NOTE
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "leg_id": {"type": "string", "format": "uuid", "description": "Leg id from get_trade_legs."},
                "price": {"type": "number", "minimum": 0},
                "quantity": {"type": "number", "exclusiveMinimum": 0},
                "commission": {"type": "number", "minimum": 0},
                "executed_at": {"type": "string", "format": "date-time", "description": "Execution time with time zone."},
                "pnl": {
                    "type": "number",
                    "description": (
                        "P&L of a closing leg of a spread, before commission. Left out, it is computed from the prices when price or quantity "
                        "changes. Not possible for trades that are not spreads."
                    ),
                },
                "confirm": _CONFIRM_SCHEMA,
            },
            "required": ["leg_id"],
        },
        "handler": _handle_edit_trade_leg,
        "permission": TokenPermission.TRADES_EDIT,
        "annotations": CHANGES,
        "needs_token": True,
    },
}
