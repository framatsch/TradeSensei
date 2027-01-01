## MCP Client Integration Guide

## Permissions and Accounts

Each token has its own permissions and sees all or only some of your accounts. You set both when you create the token under **Settings → API & Tokens**, and can change them there anytime with **Edit**. A change applies from the next request, and the token value stays the same.

| Permission | Tools |
|---|---|
| Read trades | `search_trades_advanced`, `get_trade`, `get_trade_attachments`, `get_trade_legs` |
| Document trades | `sync_trade_metadata`, `add_trade_note`, `update_trade_note`, `delete_trade_note`, `update_trade_journal`, `link_trade_playbook` |
| Change trades | `close_trade`, `edit_trade_leg` |
| Read check-ins | `list_checkins`, `get_checkin` |
| Change check-ins | `sync_checkin_metadata` |
| Read playbooks | `list_strategy_playbooks`, `get_strategy_playbook`, `get_playbook_attachments` |
| Change playbooks | `create_strategy_playbook`, `update_strategy_playbook`, `sync_playbook_metadata` |
| Change tags and annotations | create, update, and delete for taxonomies and annotation definitions |
| Read reports | `get_performance_report` |
| Start broker import | `import_from_broker` |
| _(always allowed)_ | `list_accounts`, `list_portfolios`, `get_metadata_schema`, `get_taxonomy`, `get_annotation_definition` |

- A token lists only the tools it may use. Any other call is refused with the name of the missing permission.
- A permission to document or change needs the reading permission of the same area.
- The presets are **Read only** (preselected), **Reports only**, **Document trades**, and **Document and change trades**. None of them includes **Start broker import**.
- With **Selected accounts** the token sees only the trades, notes, legs, reports, and imports of these accounts. Everything else is "not found", also trades without an account. Check-ins, playbooks, and tags belong to no account and are not limited.
- If a selected account is deleted, the token does not get access to others. It is shown as "Deleted account".
- The tools are marked as reading or changing data. If your client supports approval per tool, you can let it ask before each change.

Tokens that are older than the permissions keep their tools and see all accounts. They can now also read the legs of a trade.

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

An option spread (`is_combo`) has no `entry_price`, `exit_price` or `quantity`. It returns `combo_units` (number of spreads), `net_entry_price` and `net_exit_price` per spread instead. A positive net price is a credit, a negative one a debit. `net_exit_price` is null while the spread is open, and all three are null for combos that hold anything but options.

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

### `list_accounts`

Lists your active accounts with id, name, and broker.

| Param | Type | Required | Description |
|---|---|---|---|
| `portfolio_id` | uuid | no | Only accounts of this portfolio. |
| `broker` | enum | no | Only accounts of this type, for example `ibkr`, `schwab`, or `snaptrade`. |

With the permission **Start broker import** each account also has:

- `can_import`: whether `import_from_broker` can be used for it.
- `last_import`: the newest import, started by you, an agent, or the schedule, with `status`, `started_at`, `finished_at`, `trades_created`, and `error_message`. `interrupted` means that the import did not finish within 10 minutes, for example because the server was restarted.

### `import_from_broker`

Imports new trades of one account, like the import button in the web UI. Returns `imported_count`, `skipped_count`, and `warnings`. Edited trades are never overwritten.

| Param | Type | Required | Description |
|---|---|---|---|
| `account_id` | uuid | yes | Account with `can_import` in `list_accounts`. |
| `days` | integer | no | Past days to load, 1 to 365 (default `30`). SnapTrade ignores it and loads the full history. |

An import can take several minutes. If your client stops waiting, the import continues, and `last_import` shows the outcome. A second import of the same account is refused while one is running.

### `get_performance_report`

Returns key figures and the maximum drawdown for closed trades, and P&L, number of trades, and win rate per month, symbol, and asset class. All P&L is after commission.

| Param | Type | Required | Description |
|---|---|---|---|
| `portfolio_id` | uuid | yes | Portfolio from `list_portfolios`. |
| `account_id` | uuid | no | Only this account of the portfolio. |
| `date_from` | string (date) | no | First closing day in UTC, inclusive. |
| `date_to` | string (date) | no | Last closing day in UTC, inclusive. |

- Currencies are never added up. With several of them the figures are listed per currency, and total P&L, profit factor, and drawdown are `null`.
- Spreads have the asset class `COMBO`, trades without a known one `UNK`.
- The report contains no journals, notes, legs, or prices. A symbol that was traded once does show the result of that trade.

## Changing Trades

The tools above document trades. `close_trade` and `edit_trade_leg` change the trades themselves and need the permission **Change trades**. `get_trade_legs` shows the legs and needs only **Read trades**. None of these tools places an order at the broker.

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

**Close a spread whose long leg stays open:**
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

## Connecting a Client

The web UI shows these snippets with your address: with the new token right after you generate it, and with a placeholder under **Settings → API & Tokens → How do I connect a client?**. Below, replace `https://trades.example.com` with your address and `<YOUR_TOKEN>` with your token. In the local setup the address is `http://localhost:8000/mcp`.

### Claude Desktop

Open **Settings → Developer → Edit Config**, add this to `claude_desktop_config.json`, and restart Claude Desktop. The file only supports local programs, so [`mcp-remote`](https://github.com/geelen/mcp-remote) forwards the requests. It needs Node.js.

```json
{
  "mcpServers": {
    "tradesensei": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://trades.example.com/mcp",
        "--header",
        "Authorization:${AUTH_HEADER}"
      ],
      "env": {
        "AUTH_HEADER": "Bearer <YOUR_TOKEN>"
      }
    }
  }
}
```

Write `Authorization:${AUTH_HEADER}` without a space, because Claude Desktop on Windows breaks arguments with spaces. If your server has no HTTPS and is not on the same computer, also add `"--allow-http"` to `args`.

### Claude Connector

If your server can be reached from the internet, you need no local program. In Claude, open **Settings → Connectors → Add custom connector** and enter:

| Field | Value |
|---|---|
| URL | `https://trades.example.com/mcp` |
| Request header, name | `Authorization` |
| Request header, value | `Bearer <YOUR_TOKEN>` |

### Claude Code

```bash
claude mcp add --transport http tradesensei https://trades.example.com/mcp --header "Authorization: Bearer <YOUR_TOKEN>"
```

### Other Clients

Use the address with `/mcp`, the transport "Streamable HTTP", and the header `Authorization: Bearer <YOUR_TOKEN>`.

## Generating a Personal Access Token (PAT)

1. Log in to the Trade Sensei web UI.
2. Navigate to **Settings → API & Tokens**.
3. Click **Generate New Token**.
4. Give the token a descriptive name (e.g., `MCP Integration`) and choose when it expires. Pick a preset or single permissions, and all or only some accounts. See [Permissions and Accounts](#permissions-and-accounts).
5. Click **Generate**. The token will be displayed **once** – copy it safely.
6. Store the token in a secure location (e.g., password manager) and treat it like a password.

### Using the PAT with the MCP Server

The MCP server expects the token in the `Authorization` header as a Bearer token:

```
Authorization: Bearer <YOUR_PAT>
```

All MCP endpoints (`/mcp/*`) will reject requests without a valid PAT with `401 Unauthorized`.

### Token Rotation

- Tokens can be revoked under **Settings → API & Tokens**. To change what a token may do, use **Edit** instead.
- After revocation, generate a new token and update your client configuration.
- Rotate tokens regularly (e.g., every 90 days) to reduce risk.

### Updating and Going Back to 1.28.1

- During the update from 1.28.1, creating a token can fail for a short time. Try again when the update is finished.
- Version 1.28.1 does not know permissions and account limits. It therefore refuses every token that was created or edited by a later version with `401 Unauthorized`. Tokens that were never edited keep working.
- After going back to 1.28.1 no new tokens can be created until the database is downgraded as well (`alembic downgrade b7c4e19d2f60`). The downgrade revokes all tokens that were created or edited by the later version, and you need new ones.
