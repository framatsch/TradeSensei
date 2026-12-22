## Context

The manual sync is already broker-neutral: `POST /api/v1/broker/sync/{account_id}` → `BrokerService.sync_account()` → `adapter.remote_sync.fetch()` → `ImportService.import_trades()`. There is no scheduler in the project. Production runs several backend workers.

Known executions are dropped by their stable ID, so repeated imports create no duplicates. Override removes the protection of manually edited trades and is never used here.

## Goals / Non-Goals

**Goals:** run the existing sync at a time the user sets, and show the result.

**Non-Goals:** retries, alerts, a general job system, a trading calendar, MCP tools.

## Decisions

### D1 — Adapter flag
`BrokerAdapter.supports_scheduled_sync: bool = False`; `True` for IBKR, Schwab and SnapTrade. The scheduler never checks for a specific broker.

### D2 — Settings on the account
The existing JSONB `AccountSettings` gains `scheduled_sync_enabled` (`false`), `scheduled_sync_time` (`07:00`), `scheduled_sync_weekdays` (Monday to Friday), `scheduled_sync_timezone` (IANA name, sent by the browser) and `scheduled_sync_lookback_days` (7; the UI offers 2, 7, 14 and 30 in a collapsed "Advanced options" section). A run fetches the chosen period, or back to the last successful run plus one day if that is longer ago (at most 365 days). A 2-day setting therefore still covers the weekend on Mondays, and a longer outage leaves no gap. The account service rejects brokers without support, because the schema does not know the account type.

### D3 — A small loop in the backend
The FastAPI lifespan starts one task that checks once a minute which enabled accounts are due. An account is due when today is a selected weekday, its time passed less than 60 minutes ago, and it has no scheduled run for today. The 60 minutes cover a short restart; after a longer outage the day is skipped and the next run's lookback catches up. The weekday and `slot_date` come from the scheduled time, not from the current time, so a 23:30 run made up after midnight belongs to the right day. Each run is limited to 10 minutes and then recorded as failed. Due accounts run one after another, each in its own session, so one failure does not affect the others.

*Alternative:* a Kubernetes or host cron job. Rejected by the user: it adds a dependency outside the app.

### D4 — `broker_import_runs`
Columns: `id`, `account_id` (cascade), `user_id`, `trigger` (`scheduled`, `manual`), `slot_date`, `status` (`running`, `success`, `failed`), `started_at`, `finished_at`, `trades_created`, `executions_created`, `error_message`.

A unique index on `(account_id, slot_date)` for scheduled runs lets exactly one worker claim the day. The row is committed separately from the import, so a rolled-back import still leaves its error. A run still `running` after 30 minutes is shown as failed ("interrupted").

### D5 — Account lock
`import_trades()` and `fresh_start_import()` lock the account row with the existing `AccountRepository.lock_by_id` before they read or delete anything. A second import of the same account, whether sync or upload, waits and then finds nothing new.

The SnapTrade fetch currently writes back the whole settings object and could undo a schedule change made meanwhile. It will write only its own key.

### D6 — Connection check
Switching the sync on calls the existing connection test; if it fails, the switch stays off. At run time the fetch itself is the check: with an expired login it fails before the import starts. A separate test before each run would make IBKR generate a second report.

### D7 — Reporting
The run stores a readable error, the account list shows it, and the log gets one line. The number of new trades and executions is shown with the last success, because a report without the last trading day is not an error.

Only messages of known domain exceptions are stored, with the account's credential values removed. Anything else becomes a generic message.

### D8 — IBKR Flex client fixes
- **Date range:** it sends `period=YYYYMMDD`, which IBKR does not document. It will request a number of days (at most 365) instead, so IBKR decides which day is the latest available. IBKR's pages name this parameter both `p` and `period`; the first paper sync confirms the right one. This also applies to manual syncs.
- **Polling:** codes 1018 (too many requests) and 1019 (generation in progress) are swapped, so a report in progress aborts the sync. Polling every 2 seconds also exceeds IBKR's 10 requests per minute. New: every 10 seconds, at most 6 times.
- **Token:** HTTP errors contain the request URL with the token. Only the status code is kept.

### D9 — Protect every documented trade
An import without override can delete a trade it no longer recognizes unless `is_manually_edited` is set. Four writers add metadata without setting it: MCP `sync_trade_metadata`, bulk tagging, a trade update that changes only tags, and copying metadata to open trades of the same position. All four will set it. The migration also sets it once for existing trades that have a journal, tag, annotation, note, image or playbook.

Side effect: a protected closed trade is isolated from later imports, as today for trades edited in the UI.

### D10 — Row-level security
`accounts`, `trades` and other tables have row-level security on `app.current_user_id`, which only request handlers set. The scheduler lists users first (`users` has no policy), then sets the variable in each transaction before reading that user's accounts or importing. `broker_import_runs` gets the same policy. A test runs the scheduler with a database role that is not a superuser, because superusers bypass these policies.

## Findings (reported, not changed here)

Checked in code only, not against stored trades.

1. **Time — cause found.** The IBKR parser labels New York time as UTC. 15:12:59 against 20:12:59Z is exactly that offset. A fix must convert stored rows and ship together with the skill `unlucky-trade-doku`.
2. **Fees — cause found for combos.** A combo's `pnl` sums IBKR's `fifoPnlRealized`, and the commission is subtracted again for `net_pnl`. The SPY figures fit this.
3. **Missing close — open.** Legs closed through separate orders are not matched to a combo. Whether that happened or only the import is missing shows after the next paper sync.

## Risks / Trade-offs

- [The IBKR report is not ready at the set time] → The error or a success with 0 new executions shows it; the user syncs by hand or the next run catches up.
- [With Monday to Friday, Friday's trades arrive on Monday] → The user can add Saturday.
- [Trade Confirmation queries may handle the range differently, and their `<TradeConfirm>` elements are not read by the parser] → The working manual import suggests an Activity query; confirmed in the first paper sync before the schedule is switched on.

## Migration Plan

Deploy with the migration; nothing runs until an account is switched on. The user first syncs the paper account by hand and checks the journals. Rollback: switch the accounts off; the downgrade drops the new table and keeps the protection marks.
