## Why

Broker trades only arrive when the user starts a sync by hand. The user wants the same sync to run by itself at a set time.

## What Changes

- **Automatic sync per account, off by default.** In the account settings the user switches it on and picks a time, weekdays and how far back to fetch (default 07:00, Monday to Friday, in the user's time zone, last 7 days).
- **It runs inside the backend** and calls the existing remote sync, without override, for the chosen period, or back to the last success if that is longer ago. There is one attempt per selected day.
- **Any broker with a remote sync can use it.** The adapter declares this with one flag. It is on for IBKR, Schwab and SnapTrade.
- **Connection first.** The connection is tested when the user switches the sync on. At run time, a failed login or fetch ends the run before anything is imported.
- **Failures are shown, not ignored.** The account shows the last success and the last error. The user can then start the sync by hand as today.
- **Fixes this depends on:** one import per account at a time, three defects in the IBKR Flex client, and gaps in the import protection of documented trades (MCP metadata sync, bulk tagging, tag-only edits, copied metadata).

Not part of this change: retries, alerts by mail, a trading calendar, MCP tools, Kubernetes or host cron jobs, and corrections of stored IBKR times and combo fees (see `design.md`, "Findings").

## Capabilities

### New Capabilities
- `scheduled-broker-sync`: schedule settings per account, the daily run, and the display of its result.

### Modified Capabilities
- `broker-adapter-contract`: adapters declare whether they can run on a schedule.
- `account-centric-broker-sync`: one import per account at a time; IBKR date range, polling and credential-free errors.
- `execution-overwrite-protection`: every way of adding metadata protects the trade, including trades documented earlier.

## Impact

- **Backend:** broker adapters and contract, `broker_service.py`, `import_service.py` (account lock only), `flex_import_service.py`, `schemas/account.py`, `api/mcp.py` (one handler), `trade_service.py`, `trade_repository.py`, `main.py`; new run model, repository and scheduler module.
- **Database:** one new table, `broker_import_runs`, and a one-off marking of already documented trades as protected.
- **Frontend:** `BrokerAccountEditModal`, `PortfoliosBrokersHub`, regenerated API client.
- **Dependencies and deployment:** none added.
