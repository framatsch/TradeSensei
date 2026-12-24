## MCP Client Integration Guide

## Available Tools

### `get_metadata_schema`

Returns the active metadata vocabulary (taxonomies and annotation definitions) for the authenticated user.

| Param | Type | Required | Description |
|---|---|---|---|
| _(none)_ | object | no | No input fields are required. |

### `search_trades_advanced`

Finds trades using multi-dimensional filters across time, instrument, performance, taxonomy tags, annotation values, and portfolio scope.

| Param | Type | Required | Description |
|---|---|---|---|
| `date_from` | string (date-time) | no | Lower bound for `opened_at` (inclusive). |
| `date_to` | string (date-time) | no | Upper bound for `opened_at` (inclusive). |
| `symbol` | string | no | Case-insensitive symbol match (`ILIKE`). |
| `asset_class` | enum | no | One of `EQUITY`, `OPTION`, `FUTURE`, `FOREX`, `CRYPTO`. |
| `pnl_min` | number | no | Minimum realized P&L. |
| `pnl_max` | number | no | Maximum realized P&L. |
| `taxonomy_ids` | uuid[] | no | Must match all provided taxonomy IDs (AND semantics). |
| `annotation_filters` | object[] | no | Array of filters: `{ annotation_definition_id, operator, value }`. |
| `portfolio_id` | uuid | no | Restrict trades to accounts in one portfolio. |
| `limit` | integer | no | Page size (default `50`, max `200`). |
| `offset` | integer | no | Pagination offset (default `0`). |

### `sync_trade_metadata`

Performs bulk metadata sync for many trades in one call (notes, taxonomy assignments, annotation values).

| Param | Type | Required | Description |
|---|---|---|---|
| `trade_ids` | uuid[] | yes | Target trade IDs (owned IDs are applied, foreign/nonexistent IDs skipped). |
| `notes` | string | no | Replaces `Trade.notes` on matched trades. |
| `taxonomy_ids` | uuid[] | no | Replaces all taxonomy assignments per matched trade. |
| `annotations` | object[] | no | Upserts annotations: `{ annotation_definition_id, value }`. |

### `sync_playbook_metadata`

Performs additive, idempotent taxonomy assignment for a single playbook.

| Param | Type | Required | Description |
|---|---|---|---|
| `playbook_id` | uuid | yes | Target playbook ID (must be owned by the caller). |
| `taxonomy_ids` | uuid[] | yes | Taxonomy IDs to add. Existing assignments are preserved; duplicates are ignored. |

### `create_strategy_playbook`

Creates a new active playbook with optional markdown description.

| Param | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Playbook name, max 100 chars, unique per user. |
| `description` | string | no | Optional markdown description. |
| `target_winrate` | number | no | Optional target win rate, `0.0` to `1.0`. |

### `update_strategy_playbook`

Updates playbook metadata and can optionally assign taxonomy tags in the same call.

| Param | Type | Required | Description |
|---|---|---|---|
| `playbook_id` | uuid | yes | Target playbook ID. |
| `name` | string | no | Optional renamed playbook name (unique per user). |
| `description` | string | no | Optional markdown description update. |
| `taxonomy_ids` | uuid[] | no | Optional additive taxonomy assignment list (same semantics as `sync_playbook_metadata`). |
| `target_winrate` | number | no | Optional target win rate, `0.0` to `1.0`. |
| `is_active` | boolean | no | Optional active status update. |

### `get_trade`

Loads a single trade by ID, including core fields, the journal, taxonomy/annotation assignments, image reference count and filenames (no binary content), and embedded quick notes.

| Param | Type | Required | Description |
|---|---|---|---|
| `trade_id` | uuid | yes | Trade ID (must be owned by the caller). |

### `get_checkin`

Loads a single daily check-in by ID, including notes, market phase, custom metrics, news links, screenshot count, and full taxonomy/annotation assignment detail.

| Param | Type | Required | Description |
|---|---|---|---|
| `checkin_id` | uuid | yes | Check-in ID (must be owned by the caller). |

### `get_taxonomy`

Loads a single taxonomy definition by ID.

| Param | Type | Required | Description |
|---|---|---|---|
| `taxonomy_id` | uuid | yes | Taxonomy ID (must be owned by the caller). |

### `get_annotation_definition`

Loads a single annotation definition by ID.

| Param | Type | Required | Description |
|---|---|---|---|
| `annotation_definition_id` | uuid | yes | Annotation definition ID (must be owned by the caller). |

### `add_trade_note`

Appends a new timestamped quick note (distinct from the main journal) to a trade.

| Param | Type | Required | Description |
|---|---|---|---|
| `trade_id` | uuid | yes | Target trade ID (must be owned by the caller). |
| `content` | string | yes | Note body, max 5000 characters. |
| `emotion` | string | no | Optional emotion label, max 50 characters. |

### `update_trade_note`

Edits an existing quick note's content and/or emotion label.

| Param | Type | Required | Description |
|---|---|---|---|
| `trade_id` | uuid | yes | Parent trade ID. |
| `note_id` | uuid | yes | Note ID to update. |
| `content` | string | no | Updated note body. |
| `emotion` | string | no | Updated emotion label. |

### `delete_trade_note`

Deletes an existing quick note from a trade.

| Param | Type | Required | Description |
|---|---|---|---|
| `trade_id` | uuid | yes | Parent trade ID. |
| `note_id` | uuid | yes | Note ID to delete. |

### `update_trade_journal`

Sets (`replace`) or appends (`append`) to a single trade's main journal text — finer-grained than the bulk `sync_trade_metadata`.

| Param | Type | Required | Description |
|---|---|---|---|
| `trade_id` | uuid | yes | Target trade ID (must be owned by the caller). |
| `text` | string | yes | Journal text to set or append. |
| `mode` | enum | no | `replace` (default) or `append`. |

### `get_trade_attachments`

Returns a trade's image attachments as base64 MCP image content blocks (default) so a vision model can see the chart directly, or as presigned URLs. Bounded by `max_items` (max 4) and a 5 MB per-image inline size cap — oversized or unreadable images degrade to a URL/error entry instead of failing the call.

| Param | Type | Required | Description |
|---|---|---|---|
| `trade_id` | uuid | yes | Target trade ID (must be owned by the caller). |
| `format` | enum | no | `image` (default) or `url`. |
| `max_items` | integer | no | 1-4, default 4. |

### `get_playbook_attachments`

Returns a playbook's image attachments (same `format` semantics as `get_trade_attachments`) plus its labeled reference links as text.

| Param | Type | Required | Description |
|---|---|---|---|
| `playbook_id` | uuid | yes | Target playbook ID (must be owned by the caller). |
| `format` | enum | no | `image` (default) or `url`. |
| `max_items` | integer | no | 1-4, default 4. |

### `link_trade_playbook`

Sets or clears the linked playbook of a trade.

| Param | Type | Required | Description |
|---|---|---|---|
| `trade_id` | uuid | yes | Target trade ID (must be owned by the caller). |
| `playbook_id` | uuid | no | Playbook ID to link (must be owned by the caller). Omit when clearing. |
| `clear` | boolean | no | Set `true` to remove the existing link instead of setting one. |

## Changing Trades

The tools above document trades. Tools that change the trades themselves are on a separate endpoint, so that you can connect one without the other:

| Endpoint | Purpose | Token |
|---|---|---|
| `POST /mcp` (and the legacy `/mcp/sse`) | Search and document trades | Any valid token |
| `POST /mcp/trade-editing` | Close trades and correct their legs | Token created with **Allow changing trades** |

- A token without the permission gets `403 Forbidden` on `/mcp/trade-editing` and keeps working on `/mcp`.
- The permission is set when the token is created and cannot be changed later. Existing tokens do not have it.
- Use a separate token for this endpoint. If you revoke it, journaling is not affected.
- The endpoint supports Streamable HTTP only, not the legacy SSE transport.
- None of these tools places an order at the broker.

```bash
claude mcp add --transport http tradesensei-trade-editing \
  http://localhost:8000/mcp/trade-editing \
  --header "Authorization: Bearer <YOUR_TRADE_EDITING_PAT>"
```

### Preview and confirmation

`close_trade` and `edit_trade_leg` store nothing on the first call. They return `before`, `after`, `warnings`, and a `confirm` code. Repeating the same call with that code stores the change. If the trade has changed in the meantime, for example through an import, nothing is stored and a new preview with a new code is returned. A change is stored completely or not at all.

### `get_trade_legs`

Returns the trade, its `legs` with ids, the `open_contracts` (contract key, side, quantity, average entry), and `unlinked_executions`: executions of the same account and contracts that belong to no trade. `not_closable_reason` states why `close_trade` would refuse the trade, or is `null`.

| Param | Type | Required | Description |
|---|---|---|---|
| `trade_id` | uuid | yes | Trade ID (must be owned by the caller). |

### `close_trade`

Closes a trade in the journal, even if a leg stays open at the broker. It takes in separately imported closing trades and adds a manual closing leg for each contract that is still open.

| Param | Type | Required | Description |
|---|---|---|---|
| `trade_id` | uuid | yes | Trade to close. It keeps its ID and documentation. |
| `closing_trade_ids` | uuid[] | no | Trades that only hold closing legs of this trade, for example an imported buyback. Their legs move into the trade with the price, commission, and P&L of the broker. The closing trades are deleted; journal and tags are kept, and the preview lists what is lost. |
| `prices` | object[] | no | `{ contract, price, commission }` for every contract that is still open after that. Price `0` for a worthless contract, commission default `0`. |
| `closed_at` | string (date-time) | with `prices` | Closing time with time zone, between the opening of the trade and now, and not before a contract was opened. |
| `confirm` | string | no | Code from the preview. |

### `edit_trade_leg`

Corrects one leg and recomputes the trade.

| Param | Type | Required | Description |
|---|---|---|---|
| `leg_id` | uuid | yes | Leg ID from `get_trade_legs`. |
| `price`, `quantity`, `commission`, `executed_at` | number / date-time | at least one, or `pnl` | New values. |
| `pnl` | number | no | P&L of a closing leg of a spread. Left out, it is computed again when `price` or `quantity` changes. Refused for opening legs, and for trades that are not spreads, because their P&L always comes from the prices. |
| `confirm` | string | no | Code from the preview. |

### What later imports do

- A closed trade is protected. Later imports, including those with overwrite, do not change it. If you corrected a leg of an open trade, the correction stays and a later import can still close the trade.
- If the long leg expires or is sold after all, the import reports a warning and the trade shows a note about an execution without a trade. After a real sale, correct the price of the manual leg with `edit_trade_leg`.
- A **fresh start** import deletes and rebuilds the whole account, including manual closings.
- If one order closed the legs of several trades, its closing trade does not fit into one of them and is refused. Close each trade with stated prices instead.

## Prompt Examples

Here are some example prompts you can use directly with your connected AI client:

**Performance discovery:**
```text
Show me all losing trades from last week where my Mood annotation was below 5.
```
*(Uses: `search_trades_advanced`)*

**Automated enrichment:**
```text
Tag my trades from May 6th 2026 afternoon with 'Macro Volatility'.
```
*(Uses: `get_metadata_schema` + `search_trades_advanced` + `sync_trade_metadata`)*

**Strategy creation:**
```text
Create a Breakout Momentum playbook from these rules: enter after first pullback, risk 1R, move stop to break-even after 1R.
```
*(Uses: `create_strategy_playbook`)*

**Pattern correlation:**
```text
What is my win rate on LONG EQUITY trades in the first hour of the day?
```
*(Uses: `search_trades_advanced`)*

**Deep Dive:**
```text
Retrieve all trades tagged with 'Earnings Gap Fill' from last month, identify common mistakes among the losing trades, and suggest 3 rules to improve adherence.
```
*(Uses: `search_trades_advanced` + `get_metadata_schema`)*

**Risk Assessment:**
```text
Analyze my Max Drawdown periods over the last 90 days. Were there any correlation with specific Market Phases or specific assets?
```
*(Uses: `search_trades_advanced`)*

**Load trade and link a playbook:**
```text
Load trade 5e4ab6b2-e0be-4a08-8878-8a449026f8e2 and link it to my Breakout Momentum playbook.
```
*(Uses: `get_trade` + `list_strategy_playbooks` + `link_trade_playbook`)*

**Analyse chart and write a note:**
```text
Look at the chart on trade 5e4ab6b2-e0be-4a08-8878-8a449026f8e2, check it against the linked playbook's rules, and write your findings as a note on the trade.
```
*(Uses: `get_trade` + `get_trade_attachments` + `get_strategy_playbook` + `add_trade_note`)*

**Close a spread whose long leg stays open:** (trade editing connection)
```text
I bought back the short leg of my SPY put spread. The long leg is worthless and stays open at the broker. Close the trade in Trade Sensei and show me the preview first.
```
*(Uses: `search_trades_advanced` + `get_trade_legs` + `close_trade`)*

## Workflow Example

1) Learn the user's metadata vocabulary with `get_metadata_schema`:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "get_metadata_schema",
    "arguments": {}
  }
}
```

2) Find candidate trades with `search_trades_advanced`:

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "tools/call",
  "params": {
    "name": "search_trades_advanced",
    "arguments": {
      "date_from": "2026-05-06T13:00:00Z",
      "date_to": "2026-05-06T20:00:00Z",
      "symbol": "NVDA",
      "limit": 50,
      "offset": 0
    }
  }
}
```

3) Enrich those trades in bulk with `sync_trade_metadata`:

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "method": "tools/call",
  "params": {
    "name": "sync_trade_metadata",
    "arguments": {
      "trade_ids": [
        "5e4ab6b2-e0be-4a08-8878-8a449026f8e2",
        "73bd8cc4-54c1-4b72-b5f8-d6f3f7e3f8b3"
      ],
      "taxonomy_ids": ["f2a60a74-8505-4f2b-9279-755ca7f1f6de"],
      "notes": "MCP bulk enrichment for macro volatility review"
    }
  }
}
```

## Constraints & Limits

- `sync_trade_metadata` accepts a maximum of 50 `trade_ids` per call.
- `search_trades_advanced` page size maximum is 200 results.
- `annotation_filters` require either a `symbol` filter or a full `date_from` + `date_to` range.

### Claude Desktop Configuration (using SSE Proxy)

Create or edit `claude_desktop_config.json` to include the following `sse_proxy` block. This tells Claude Desktop to launch the official `@modelcontextprotocol/sse-proxy` which translates stdio to the MCP SSE endpoint and injects the PAT.

```json
{
  "sse_proxy": {
    "command": "npx",
    "args": [
      "-y",
      "@modelcontextprotocol/sse-proxy",
      "http://localhost:8000/mcp/sse"
    ],
    "env": {
      "AUTHORIZATION": "Bearer <YOUR_PAT>"
    }
  }
}
```

Replace `<YOUR_PAT>` with the token generated in the previous section.

### OpenCode Configuration Example

For OpenCode, set the `AUTHORIZATION` environment variable before invoking the client:

```bash
export AUTHORIZATION="Bearer <YOUR_PAT>"
opencode --mcp http://localhost:8000/mcp/sse
```

### Claude Configuration Example
```bash
claude mcp add tradesensei \
  npx mcp-remote http://localhost:8000/mcp/sse \
  --header "Authorization: Bearer  <YOUR_PAT>"
```


## Generating a Personal Access Token (PAT)

1. Log in to the Trade Sensei web UI.
2. Navigate to **Settings → API & Tokens**.
3. Click **Generate New Token**.
4. Give the token a descriptive name (e.g., `MCP Integration`) and choose when it expires. Leave **Allow changing trades** off unless the token is for the [trade editing connection](#changing-trades).
5. Click **Generate**. The token will be displayed **once** – copy it safely.
6. Store the token in a secure location (e.g., password manager) and treat it like a password.

### Using the PAT with the MCP Server

The MCP server expects the token in the `Authorization` header as a Bearer token:

```
Authorization: Bearer <YOUR_PAT>
```

All MCP endpoints (`/mcp/*`) will reject requests without a valid PAT with `401 Unauthorized`.

### Token Rotation

- Tokens can be revoked from the **API Tokens** page.
- After revocation, generate a new token and update your client configuration.
- Rotate tokens regularly (e.g., every 90 days) to reduce risk.
