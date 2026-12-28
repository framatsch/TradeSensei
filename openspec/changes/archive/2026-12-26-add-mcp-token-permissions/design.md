## Context

`app/api/mcp.py` serves 32 tools for a token with `can_edit_trades` and 29 for any other. Tokens work only for MCP; the settings API needs a login in the web UI.

Checked on 1.28.1:
- Trades, legs and imports belong to an account. Check-ins, playbooks, tags and annotation definitions do not.
- Row level security cannot carry the account limit, because the migration that introduced it states that the database role bypasses it.
- A SQLAlchemy `with_loader_criteria` filter on the session restricts selects of single columns, counts, aliases, joins and bulk updates of `Trade`. This was tried out on the generated SQL.
- `BrokerService.sync_account` records the run, commits it before the broker answers, and stores failures without secrets.
- `BrokerService.sync_account` neither checks for a running import nor for an inactive account.
- A client that disconnects does not cancel the running request. This was tried out with the installed versions. Only a restart of the server does.
- The figures of the older metrics service are partly before and partly after commission, and it adds up different currencies. `AnalyticsService`, behind the reporting pages, uses P&L after commission throughout and separates currencies.
- `AnalyticsService` treats an empty account list as "all accounts".
- The backend runs with two replicas, and a new version migrates the database at its start while the old one still serves requests.

The spec was reviewed by Antigravity against the code. Every finding was checked before it was adopted.

Decided by the user: the report shows P&L per symbol, a token limited to accounts may change shared data if its permissions allow it, and a new token starts with "Read only".

VisioTrade has two scopes, read and write. Order Hub has fine scopes, a provider limit per key, and presets. This change takes the scopes and presets from there, and the account limit in place of the provider limit.

## Goals / Non-Goals

**Goals:**
- One token per agent with exactly the rights it needs, adjustable at any time.
- An update that changes nothing for existing tokens.

**Non-Goals:**
- Limiting check-ins, playbooks or tags to accounts. They have no account.
- Permissions per single tool. The client already offers this with allow, ask and deny.
- Uploading files, "fresh start", or overwriting edited trades over MCP.
- Changing accounts, broker access or tokens over MCP.
- Order rights. TradeSensei places no orders.

## Decisions

### D1: Ten permissions

| Permission | Tools |
|---|---|
| `trades:read` | `search_trades_advanced`, `get_trade`, `get_trade_attachments`, `get_trade_legs` |
| `trades:document` | `sync_trade_metadata`, `add_trade_note`, `update_trade_note`, `delete_trade_note`, `update_trade_journal`, `link_trade_playbook` |
| `trades:edit` | `close_trade`, `edit_trade_leg` |
| `checkins:read` | `list_checkins`, `get_checkin` |
| `checkins:write` | `sync_checkin_metadata` |
| `playbooks:read` | `list_strategy_playbooks`, `get_strategy_playbook`, `get_playbook_attachments` |
| `playbooks:write` | `create_strategy_playbook`, `update_strategy_playbook`, `sync_playbook_metadata` |
| `tags:write` | `create_`, `update_`, `delete_taxonomy`; `create_`, `update_`, `delete_annotation_definition` |
| `reports:read` | `get_performance_report` |
| `import:run` | `import_from_broker` |

Five tools need no permission of their own, because the others need their ids: `list_accounts`, `list_portfolios`, `get_metadata_schema`, `get_taxonomy`, `get_annotation_definition`. They show names, never figures. The import fields of `list_accounts` (D5) appear only for a token with `import:run`.

A changing permission requires the reading one of its area. The API refuses a set without it, the dialog ticks it automatically.

`get_trade_legs` only reads, so it moves to `trades:read`. This is the one tool that existing tokens gain.

Each entry in the tool list names its permission. A test fails for a tool without one, so a new tool cannot be open by accident.

### D2: Two columns

`scopes` (text array, not null, at least one entry by a database check, no default after the migration) and `account_ids` (UUID array, `NULL` means all accounts). An empty list is refused. A deleted account stays in the list without effect, so a limit never turns into "all accounts".

The migration gives existing tokens `trades:read`, `trades:document`, `checkins:read`, `checkins:write`, `playbooks:read`, `playbooks:write` and `tags:write`. Tokens with `can_edit_trades` also get `trades:edit`. The old column is not used any more, but stays in this release, because 1.28.1 still reads it during the rollout. It is dropped in a later release.

**The old version must not accept limited tokens.** 1.28.1 knows neither column and would give a "reports only" token access to all accounts and documentation, during the rollout and after a rollback. A token that is created or edited by the new version is therefore stored with a marked hash: `v2` followed by the first 62 of the 64 hex digits of its SHA-256. This fits the column and keeps 248 bits. The new version looks for both forms, 1.28.1 finds nothing and answers 401. Editing converts an unmarked stored value without knowing the token and leaves a marked one as it is.

During the rollout the request to create a token can also reach 1.28.1, which would ignore the limits and store an unmarked token. The missing default makes the database refuse this, so creating fails until the rollout is finished. The same holds after a return to 1.28.1 without the downgrade.

*Rejected:* stopping the old version before the update. It protects the rollout, but not a rollback.

### D3: Editing a token

`PATCH /api/v1/settings/tokens/{id}` changes name, permissions and accounts. It needs the login of the web UI, so an agent cannot extend its own rights. Permissions are read from the database on every request, therefore changes apply at once. The expiry cannot be changed.

- A field that is not sent stays as it is. When creating a token, missing permissions mean "Read only", and `null` is refused there as well. `account_ids: null` removes the limit and has to be sent explicitly. `null` for name or permissions is refused. Renaming can thus never widen a token.
- Editing and revoking lock the token row and check its state under the lock. An edit can never follow a revocation.
- Accounts already in the list may stay even if they were deleted. The dialog shows them as "Deleted account". Every added account must belong to the user.

This replaces the earlier rule that a permission is fixed at creation. The rule protected against silent extension, which the login and the audit entry cover as well.

### D4: Account limit in one place

For a limited token the MCP session gets one filter. It covers `Trade`, `LogicalExecution`, `Account` and `BrokerImportRun` by their account, and `TradeNote` by its trade. It applies to select, update and delete, to aliases, and to relationships that are loaded later. Every tool is covered, including later ones. Trades and legs without an account are hidden. Whatever is outside the limit is "not found", with the same text as for an id that does not exist.

`list_portfolios` needs its own condition: only portfolios with an allowed account, active or not, because searches and reports include inactive accounts too. `list_accounts` keeps showing only active ones.

**Results must not depend on the limit.** Some calculations look at more than the given trade, for example duplicates in the import, or legs without an account. Four tools therefore first check every given id with the filter, and then work without it: `get_trade_legs`, `close_trade`, `edit_trade_leg` and `import_from_broker`. What they return beyond the given trade belongs to the same account, as today.

| Tool | Check with the filter | If it fails |
|---|---|---|
| `get_trade_legs` | the trade | trade not found |
| `close_trade` | the trade and every closing trade | that trade not found |
| `edit_trade_leg` | the trade of the leg, not the account of the leg | leg not found |
| `import_from_broker` | the account | account not found |

A leg without an account stays editable this way, and a leg can never lead to a trade outside the limit.

*Rejected:* a condition in every tool. One forgotten query would leak data.

The legacy transport ties an open stream only to the user today, and a client may name the session id itself. A limited token that knows the id could open the stream again and receive the answers for another token of the same user. A stream is therefore tied to the token that opened it, and an id in use cannot be opened again. Both are refused with the existing answers for an invalid session (400) and a foreign session (403).

### D5: Import

`import_from_broker(account_id, days=30)` calls `BrokerService.sync_account` with recorded runs, the same path as the button in the web UI, and with the same matching of trades within the portfolio. Edited trades are never overwritten. As in the web UI, SnapTrade ignores `days` and loads the full history; the tool description says so.

Order of the steps:

1. Check the account limit, and that `can_import` is true. Otherwise refuse, without a run record. An account without a portfolio is refused with this reason, not as "not found".
2. Lock the account row with `FOR NO KEY UPDATE SKIP LOCKED`, and refuse if it is locked already. Refuse as well if a manual or scheduled run of the account that started less than 10 minutes ago is still `running`. Otherwise store the new run and commit, which releases the lock. The step must not wait: a running import holds this lock while it stores trades, so a waiting call would find it finished and import a second time. A trade that is being edited at that moment also leads to the refusal; the text says "busy, try again". `sync_account` gets an optional parameter for this check; without it the web UI behaves as today. 10 minutes is the time limit of a run, so a crashed run does not block forever.
3. Fetch and import.
4. Commit before answering, so that a reported import is really stored.

The answer has `imported_count`, `skipped_count` and `warnings`. The warnings combine the two lists `errors` and `warnings` of the result, because parser messages are in the first one. The activity log is left out. On a failure the agent gets the text of `format_safe_sync_error`, never the original exception, which can contain addresses with access data.

One call imports one account. For "all" the agent calls it per account. `list_accounts` gains two fields for this, and its `broker` filter accepts all account types:

- `can_import`: the account is active, has a portfolio, its broker supports automatic import, and access data is stored as shown in the web UI (`has_api_keys`). It does not say whether the data is complete or still accepted.
- `last_import`: the newest run, manual or scheduled, with `status`, `started_at`, `finished_at`, `trades_created` and `error_message`, or null. A run that is `running` for more than 10 minutes is shown with the status `interrupted` and the message "Interrupted".

A broker can take minutes, longer than some clients wait. The import continues, and the agent reads the outcome from `last_import`.

### D6: Report

`get_performance_report(portfolio_id, account_id?, date_from?, date_to?)` returns the key figures and the maximum drawdown of `AnalyticsService` for closed trades, and P&L, number of trades and win rate per month, symbol and asset class. The dates are whole days, inclusive, by closing date in UTC.

- The breakdowns use the same trades and the same P&L after commission as the key figures, so they add up to the total. This needs one new query in `AnalyticsRepository`. The older charts by symbol and asset class in the web UI show P&L before commission and can differ.
- Different currencies are never added up. Each breakdown entry has its currency (`UNK` if the trade has none). With several currencies the money figures are given per currency, as on the reporting page, and total, profit factor and drawdown are null. The service computes the profit factor across currencies in this case and reports a drawdown of 0; the report does not pass these on. The reporting page itself is not changed here.
- Spreads are listed as `COMBO`, also merged ones that still have the asset class of their legs. Other trades without an asset class are listed as `UNK`.
- The figures are always computed anew. The cached ones of the reporting page can miss an import for up to 5 minutes and would then not fit the breakdowns.
- Curves, and lists of trade ids, are left out.
- A portfolio that does not belong to the user is not found.

For a limited token the report covers the allowed accounts of the portfolio, or the given one of them. If none is left, the portfolio is not found. The allowed accounts are always passed to the service as a sorted list: its cache does not know the session filter, and the page would otherwise show the figures of the allowed accounts as those of all. An empty list must never be passed, because the service reads it as "all accounts".

A given `account_id` must belong to the portfolio, for every token. Otherwise it is not found. Closed trades of inactive accounts count.

A symbol that was traded once shows the result of that trade. This is accepted: "reports only" keeps journals, notes, legs and prices private, not every single result.

### D7: Hints

They are hints for the client, the server enforces the permissions regardless.

| Tools | `readOnlyHint` | `destructiveHint` |
|---|---|---|
| All with a `:read` permission, and the five without a permission | true | – |
| `add_trade_note`, `create_…`, `link_trade_playbook`, `sync_checkin_metadata`, `sync_playbook_metadata`, `import_from_broker` | false | false |
| `update_…`, `delete_…`, `close_trade`, `edit_trade_leg`, `sync_trade_metadata` (can replace the journal) | false | true |

### D8: Audit

Editing a token writes `pat.updated` with token id, the new permissions and whether accounts are limited. An import writes `import.completed` or `import.failed` with account id, token id and the counts. No token values, account numbers, access data or P&L.

## Risks / Trade-offs

- [Return to 1.28.1] → Tokens created or edited since the update stop working there (D2), all others work as before. The downgrade of the migration revokes the former, because a later update could no longer tell which rights they had. The release notes say so.
- [Creating or editing a token during the rollout] → Fails when the request reaches the old version. The user repeats it a few minutes later.
- [Changing shared data with an account limit] → Renaming or archiving a tag, or changing a playbook, shows on all accounts. The dialog says so. The refusal to narrow a tag that is in use names the number of trades of all accounts today; over MCP the numbers are left out.
- [An agent imports too often] → One run per account at a time, and the broker has its own limits. The client can ask before each call.
- [Tool list cached by the client] → After a change some clients must reconnect to see new tools. Refusals work at once.

## Migration Plan

The migration runs at the start of the new version, as always, and only adds columns. Old and new version can run side by side: existing tokens work on both, new and edited ones only on the new version. The downgrade revokes every token with a marked hash and drops both columns.
