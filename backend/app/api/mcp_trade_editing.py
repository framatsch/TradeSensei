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

"""Separate MCP endpoint with the tools that change trades.

It has its own tool list, so that a client can connect the documentation tools
without these, and it needs a token with the permission ``can_edit_trades``.
"""

import uuid
from functools import partial
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.mcp import _handle_streamable_request
from app.core.database import get_session
from app.core.deps import get_trade_editing_pat
from app.core.exceptions import ExecutionNotFoundError, TradeNotFoundError
from app.models.pat import PersonalAccessToken
from app.schemas.trade_edit import CloseTradeParams, EditTradeLegParams, GetTradeLegsParams
from app.services.trade_edit_service import TradeEditService

router = APIRouter(prefix="/mcp", tags=["mcp"])


async def _handle_get_trade_legs(user_id: uuid.UUID, db: AsyncSession, arguments: dict[str, Any], token_id: uuid.UUID) -> dict[str, Any]:
    params = GetTradeLegsParams.model_validate(arguments)
    try:
        return await TradeEditService(db).get_trade_legs(params.trade_id, user_id)
    except TradeNotFoundError as exc:
        raise ValueError(str(exc)) from exc


async def _handle_close_trade(user_id: uuid.UUID, db: AsyncSession, arguments: dict[str, Any], token_id: uuid.UUID) -> dict[str, Any]:
    params = CloseTradeParams.model_validate(arguments)
    try:
        return await TradeEditService(db).close_trade(params, user_id, token_id)
    except TradeNotFoundError as exc:
        raise ValueError(str(exc)) from exc


async def _handle_edit_trade_leg(user_id: uuid.UUID, db: AsyncSession, arguments: dict[str, Any], token_id: uuid.UUID) -> dict[str, Any]:
    params = EditTradeLegParams.model_validate(arguments)
    try:
        return await TradeEditService(db).edit_trade_leg(params, user_id, token_id)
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

_TRADE_EDITING_TOOLS: dict[str, dict[str, Any]] = {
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
        "mutating": False,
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
        "mutating": True,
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
        "mutating": True,
    },
}


@router.post(
    "/trade-editing",
    summary="MCP Streamable HTTP transport for changing trades",
    response_model=None,
    responses={
        401: {"description": "Missing or invalid PAT."},
        403: {"description": "The PAT does not have the permission to change trades."},
    },
)
async def mcp_trade_editing(
    request: Request,
    pat: Annotated[PersonalAccessToken, Depends(get_trade_editing_pat)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> JSONResponse | StreamingResponse:
    """Handle MCP messages for the trade editing tools (POST /mcp/trade-editing)."""
    user_id, token_id = pat.user_id, pat.id
    # SET LOCAL takes no parameters; the value is always a UUID. Same pattern as get_session_with_rls.
    await db.execute(text(f"SET LOCAL app.current_user_id = '{user_id}'"))  # noqa: S608
    tools = {name: {**tool, "handler": partial(tool["handler"], token_id=token_id)} for name, tool in _TRADE_EDITING_TOOLS.items()}
    return await _handle_streamable_request(request, user_id=user_id, db=db, tools=tools, server_name="Trade Sensei Trade Editing")


# Applied edits write their own audit event with the trade id.
mcp_trade_editing.audit_metadata = {"skip_audit": True}  # type: ignore[attr-defined]
