## Why

The user's agent compares VisioTrade with TradeSensei. Over MCP it can only write documentation today, so it cannot correct a trade itself.

The main case comes from IBKR paper trading. A spread often cannot be closed as one order, because the far out-of-the-money long leg has no bid. The short leg is bought back and the worthless long leg stays open at the broker. TradeSensei then keeps the spread open and shows the buyback as a separate trade.

## What Changes

- Tools of their own for changing trades, in the MCP connection the user already has. The client can ask for approval per tool, so documenting and changing trades are allowed separately.
- A permission on the access token, "Allow changing trades". It is off by default, and existing tokens do not get it. Without it the connection neither lists nor runs these tools.
- Three tools:
  - `get_trade_legs` shows a trade with its legs and what is still open.
  - `close_trade` closes a trade, including a leg that is still open at the broker. It takes in the separate trades that the import built from the closing fills.
  - `edit_trade_leg` corrects price, quantity, commission, time or P&L of one leg.
- Every change needs two calls: a preview, and a second call with the confirmation code from that preview. If the data changed in between, nothing is written.
- Bug fix: correcting a leg of an open spread no longer marks the spread as closed. This also applies to the web UI.
- The MCP guide names a token "Scope" field that does not exist. The guide is corrected.

Not included: deleting, partial close, creating trades, stop loss and take profit, and merging beyond what `close_trade` does. Reasons are in the design.

## Capabilities

### New Capabilities

- `mcp-trade-editing`: the tools that change trades, their permission check, and their safety rules.

### Modified Capabilities

- `pat-management`: tokens carry the trade editing permission, in the API and in the settings.
- `execution-leg-editor`: correcting a leg of an open spread keeps it open.

## Impact

- **Backend:** `app/api/mcp.py` (tools depend on the token), a new `app/api/mcp_trade_editing.py`, a new `app/services/trade_edit_service.py`, `app/core/deps.py`, token model, schema, repository and service, `app/services/execution.py`, and one optional parameter on `TradeService.merge_trades`.
- **Database:** one Alembic migration with one boolean column on `personal_access_tokens`.
- **Frontend:** one checkbox when creating a token, one column in the token list, help text, regenerated API client.
- **Unchanged:** import pipeline, aggregator, broker adapters, existing MCP tools, merging in the web UI.
- **Docs:** `docs/mcp-client-integration.md`, `CHANGELOG.md`.
