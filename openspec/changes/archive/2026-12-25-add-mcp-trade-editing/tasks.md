## 1. Token permission

- [x] 1.1 Add `can_edit_trades` to the token model with an Alembic migration (not null, default false); check upgrade and downgrade
- [x] 1.2 Pass it through schema, repository, service and `POST/GET /api/v1/settings/tokens`; test the default and the explicit value
- [x] 1.3 Add a dependency that authenticates the token like today, answers 403 without the permission, and returns user and token id

## 2. Interface

- [x] 2.1 Give `_dispatch_jsonrpc` the tool list and server name as parameters; existing MCP tests pass unchanged
- [x] 2.2 Add `POST /mcp/trade-editing` in `app/api/mcp_trade_editing.py` with its own tool list, mounted with `MCP_ENABLED` and excluded from the automatic audit entry
- [x] 2.3 Test every transport: 401, 403 (also for an unreadable message), separate tool lists, editing tool by name on `/mcp` and `/mcp/messages`, documentation tools with a token without the permission, `MCP_ENABLED=false`

## 3. Edit service

- [x] 3.1 Add pure functions for contract key, open quantity and first-in-first-out entry price; unit tests with multiplier, ratio spread, partly closed contract and missing `conid`
- [x] 3.2 Add `TradeEditService` with savepoint run, confirmation code, account lock before loading, and cache invalidation after an applied edit; test preview, changed data, error in a later step, and a concurrent import
- [x] 3.3 Implement `get_trade_legs`
- [x] 3.4 Add `survivor_id` to `TradeService.merge_trades`; existing merge tests pass unchanged
- [x] 3.5 Implement `close_trade` with all refusals and warnings
- [x] 3.6 Split `ExecutionService.update_execution` into a part without commit, keep open spreads open there, and implement `edit_trade_leg` on it
- [x] 3.7 Protect the trade and write one audit event for applied edits only

## 4. Integration tests with the real import

- [x] 4.1 Close with the imported buyback, with two separate closing trades, and before the buyback is imported; then unrelated import, buyback, expiry, sale, and overwrite import, with P&L, legs and documentation checked after each step
- [x] 4.2 Close a trade that was merged in the web UI after the first leg; a single stock; a single option with and without `conid`
- [x] 4.3 Close a spread while a second trade holds the same contract
- [x] 4.4 Edit legs of a closed stock trade, an open spread and a manual closing leg, each followed by an import
- [x] 4.5 In each follow-up import assert that a new execution was inserted, so that the rebuild really ran

## 5. Settings

- [x] 5.1 Regenerate the API client
- [x] 5.2 Add the checkbox to `GenerateTokenModal`, the permission to `TokenList`, and a short text with the second address, following `docs/DESIGN.md`; extend the Jest test

## 6. Docs and checks

- [x] 6.1 Update `docs/mcp-client-integration.md`: second connector, separate token, tools, preview, "fresh start", and the wrong "Scope" step; update `help-content.ts`
- [x] 6.2 Add the changelog entry
- [x] 6.3 Run ruff, `mypy --strict`, the full backend suite, and frontend lint, types and tests

## 7. One connection instead of two

- [x] 7.1 Offer the tools at `/mcp` and over the legacy transport for tokens with the permission, with hints; remove `/mcp/trade-editing`
- [x] 7.2 Test list and call with and without the permission on both transports
- [x] 7.3 Regenerate the API client; correct settings text, help, guide, README and changelog
- [x] 7.4 Run ruff, `mypy --strict`, the full backend suite, and frontend lint, types and tests
