## 1. Safeguards for the existing import

- [x] 1.1 Lock the account row in `import_trades()` and at the start of `fresh_start_import()`; test two concurrent imports and a fresh start during an import.
- [x] 1.2 Mark trades as manually edited in MCP `sync_trade_metadata`, bulk tagging, tag-only updates and metadata propagation; test an import after each.
- [x] 1.3 Test that a documented open trade (single-leg and put spread) receives its close and keeps its ID and all metadata.
- [x] 1.4 Mark already documented trades as protected in the migration; test it.

## 2. IBKR Flex client

- [x] 2.1 Request a number of days instead of sending a date as `period`.
- [x] 2.2 Correct codes 1018 and 1019 and the polling interval.
- [x] 2.3 Keep URLs out of errors and set the `httpx` logger to `WARNING`; test with a dummy token.

## 3. Scheduled sync

- [x] 3.1 Add `supports_scheduled_sync` to the adapters.
- [x] 3.2 Add the five schedule fields to `AccountSettings` with validation, reject unsupported brokers in the account service, and make the SnapTrade fetch write only its own settings key.
- [x] 3.3 Add the `broker_import_runs` model, repository and migration with its row-level security policy (via `/db-migration`).
- [x] 3.4 Record scheduled and manual syncs around `BrokerService.sync_account()`, with redacted errors, a 10-minute limit and the number of new executions from `ImportResult`. Pass both `days` and `from_date`, because Schwab reads the first and SnapTrade the second.
- [x] 3.5 Add the scheduler module and start it in the FastAPI lifespan; keep the due check a pure function and set `app.current_user_id` in each transaction.
- [x] 3.6 Test the due check (weekday, clock change, missed start across midnight), the lookback after a weekend and a long outage, a hanging run, two workers, one failing account, a rolled-back import, importing the same data twice, and a database role without superuser rights.

## 4. Frontend

- [x] 4.1 Add last success (with counts) and last error to the account response and regenerate the client (via `/openapi-sync`).
- [x] 4.2 Add switch, time and weekdays to `BrokerAccountEditModal`, with the lookback in a collapsed "Advanced options" section; run the connection test when switching on.
- [x] 4.3 Show the last result in `PortfoliosBrokersHub`, following `docs/DESIGN.md`; add tests for both components.

## 5. Completion

- [x] 5.1 Run ruff, `mypy --strict` and all tests; the golden master must pass unchanged.
- [x] 5.2 Update `AGENTS.md`, `docs/dev-guide.md` and `CHANGELOG.md`.
- [x] 5.3 Moved out of this change at the user's request: the user checks the sync by hand in production after the release. Not verified here; the last manual attempt failed with an expired Flex token.
