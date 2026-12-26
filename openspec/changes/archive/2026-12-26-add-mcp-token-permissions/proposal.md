## Why

An MCP token has one switch today, "Allow changing trades". Everything else is always allowed: every token can read all accounts and change journals, check-ins, playbooks and tags. The switch can only be set when a token is created, so a new permission forces the user to replace the token in every agent.

The user wants to decide per token what an agent may do and on which accounts, for example "reports only", and to change this later without a new token.

## What Changes

- Each token gets a set of permissions, by area and by reading or changing, instead of the one switch.
- A token can be limited to selected accounts.
- Name, permissions and accounts of an existing token can be changed in the settings. The token itself stays the same, and the change applies from the next request.
- Presets fill in the common cases: "Read only", "Reports only", "Document trades", "Document and change trades".
- Two new tools, each with its own permission:
  - `import_from_broker` starts the import of one account whose broker access is stored, for example IBKR Flex.
  - `get_performance_report` returns key figures without giving access to single trades.
- Every tool tells the client whether it reads or changes data, so that the client can ask before each change.
- Existing tokens keep what they can do today. They only gain reading the legs of a trade.

This builds on `add-mcp-trade-editing`, which is released. Its tools and safety rules stay. Only its permission switch is replaced.

## Capabilities

### New Capabilities

- `mcp-token-permissions`: permissions, account limit, and how the MCP connection enforces them.
- `mcp-broker-import`: starting a broker import over MCP.
- `mcp-performance-report`: key figures over MCP.

### Modified Capabilities

- `pat-management`: tokens can be edited; permissions and accounts replace the trade editing switch.
- `mcp-trade-editing`: the tools need `trades:edit` instead of `can_edit_trades`.

## Impact

- **Backend:** `app/api/mcp.py`, `app/api/mcp_trade_editing.py`, token model, schema, repository, service and settings endpoint. The import uses `BrokerService.sync_account`, which gets an optional check for a running import. The report uses `AnalyticsService` and one new query.
- **Database:** one Alembic migration, two columns on `personal_access_tokens`. Tokens created or edited since then do not work on 1.28.1.
- **Frontend:** one dialog for creating and editing a token, token list, help text, regenerated API client.
- **Unchanged:** import pipeline, broker adapters, the import button in the web UI, the address `/mcp`, and existing tools except `list_accounts` (more fields and account types) and the refusal text of `update_taxonomy`.
- **Docs:** `docs/mcp-client-integration.md`, `CHANGELOG.md`.
