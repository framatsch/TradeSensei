## Context

Broker ingestion runs through exactly one pipeline. Each broker is one `BrokerAdapter` (`app/services/brokers/contracts.py`) registered in `registry.py`, with optional capability slots `file_import`, `account_binding`, `remote_sync` and `connection`. `BrokerService.sync_account` resolves the adapter by `AccountType`, calls `remote_sync.fetch()` (which returns an unparsed `FetchedPayload` as bytes) and hands it to `ImportService.import_trades()`. That method binds and parses via the adapter and persists `BrokerRawTransaction` rows (`ON CONFLICT (id) DO NOTHING`), then rebuilds the FIFO projection. The pipeline must not branch on a broker (guard test `tests/unit/test_import_service_broker_agnostic.py`).

Terms from the original feature request mapped to the codebase:

| Request term | Codebase reality |
|---|---|
| `SnapTradeImporter` / `ImportProvider` / factory | `BrokerAdapter` constant + `_ADAPTERS` registry |
| `NormalizedExecution` / `ExecutionLegCreate` | `BrokerRawTransactionCreate` inside `CanonicalImportBatch` |
| `external_id` + `account_id` dedup | raw ID `{user}:{broker}:{account}:{native}` via `ImportPolicy(account_scoped_identity=True)` |
| `ImportRun` / import history | **does not exist**; out of scope (see Non-Goals) |
| Cash-flow handlers | **do not exist** (`cash_transactions` was dropped); IBKR/Schwab filter cash rows |
| Option lifecycle logic | **none today**. Schwab drops `RECEIVE_AND_DELIVER`; IBKR receives lifecycle rows as plain trades |
| Kraken importer | does not exist |
| `/api/integrations/...`, `/api/accounts/{id}/imports` | routes live under `/api/v1/...`; sync is `POST /api/v1/broker/sync/{account_id}` |

Other constraints:
- **Async only.** `mypy --strict`. `Decimal` for money, UTC datetimes. The service layer owns transactions: the request session commits at the end and rolls back on error (`core/database.py:72`).
- **Credential storage.** Broker secrets are stored only per account (`AccountProperty`, Fernet via `app/utils/encryption.py`). `GET …/accounts/{id}/credentials` returns all stored properties decrypted. **Product decision for this change:** no schema change except the enum value.
- **Personal key auth (SnapTrade).**
  - Requests are signed with HMAC-SHA256 over the canonical JSON `{"content","path","query"}`, keyed with `consumerKey`, and sent in the `Signature` header. Each request also carries the `clientId` and `timestamp` query params.
  - No `userId`/`userSecret` is involved.
  - SnapTrade documents Personal keys as intended for one's own accounts.
- **Data endpoint.** `GET /accounts/{accountId}/activities` is **deprecated**. Its replacement is `GET /accounts/{accountId}/transactions` (`Activity` schema).
  - Fields: `transaction_id` (nullable), `type`, `date`, `description`, `instrument` (discriminated by `kind`; options carry OCC `symbol`, `option_type`, `strike_price`, `expiration_date`, `multiplier`, `underlying`), `priced_in`, `amount`, `price`, `units`, `fee`, `fx_rate`. Numbers come as decimal strings.
  - Pagination: `offset`/`limit` (≤ 1000), response `{data, pagination: {offset, limit, total}}`.
  - Freshness: refreshed daily with a one-day delay. A disabled connection still returns its last cached history.
- **Rate limit (Personal).** 10 requests/min per `(clientId, accountId)` and 250/min per client. A `429` carries `X-RateLimit-Account-Reset` / `X-RateLimit-Reset`.
- **Connections.** `GET /authorizations[/{id}]` returns `disabled` and `disabled_date`. Reconnect uses `POST /snapTrade/login` with `reconnect=<authorizationId>`, which returns a `redirectURI` valid for 5 minutes.

## Goals / Non-Goals

**Goals:**
- SnapTrade is one more `BrokerAdapter`. There are zero changes to `ImportService`, `aggregator.py`, `BrokerService.sync_account` and the upload route.
- Each user brings their own key, stored per SnapTrade account. The `consumer_key` never leaves the backend (write-only).
- No schema change except the `accounttype` enum value.
- One TradeSensei account maps to exactly one SnapTrade sub-account, enforced by the link service (row lock) and on every import.
- Re-syncs with overlapping windows are idempotent.
- Option trades and option lifecycle events close positions correctly.
- An expired brokerage connection is surfaced with a machine-readable code and a reconnect path.

**Non-Goals:**
- A central import-run history (`ImportRun`) and a history UI. This is a separate, broker-neutral change.
- Cash-flow, dividend or interest import. No data model exists for them.
- Automatic split import from SnapTrade (no ratio is supplied). The user gets a warning instead.
- Scheduled or background sync. No scheduler exists; sync stays user-triggered.
- The Commercial-key / `registerSnapTradeUser` mode, and trading/order placement.
- Futures and crypto via SnapTrade in v1. These are skipped with a warning.
- Synthesizing the underlying stock leg for assignment or exercise (see Open Questions).

## Decisions

### D1 — One adapter, payload passed through unchanged
`app/services/brokers/snaptrade/adapter.py` defines `SNAPTRADE_ADAPTER = BrokerAdapter(key=BrokerType.SNAPTRADE, account_type=AccountType.SNAPTRADE, policy=ImportPolicy(account_scoped_identity=True, self_heal_pending_protected_close=False), file_import=…, account_binding=…, remote_sync=…, connection=…)`. `self_heal_pending_protected_close` stays `False` (it was a one-off legacy Schwab repair switch), and `ImportService`, `aggregator.py`, and `BrokerService.sync_account` remain completely untouched.

- `remote_sync.fetch()` returns the following `FetchedPayload` with filename `snaptrade_transactions_sync.json`:
  ```json
  {"format":"snaptrade.transactions","snaptrade_account_id":"…","transactions":[<raw Activity objects, unchanged>],"orders":[<optional raw OrderV2 objects for untimed timestamp enrichment, omitted when empty/skipped>]}
  ```
  When any fetched transaction has an untimed date (`YYYY-MM-DD` / `00:00:00Z`) within the 90-day orders lookback (+5-day buffer), `fetch()` calls `GET /accounts/{accountId}/orders/v2?days=90` best-effort (re-raising `BrokerReauthorizationRequiredError`, logging & falling back to `[]` on non-auth errors) and includes the raw `orders` array unchanged.
- The pure parser lives in `app/utils/parsers/snaptrade_json.py` (no DB, no HTTP). `file_import` wraps it and accepts `json`. A manual upload of the same envelope therefore works too, which is useful for support and fixtures.

*Alternative:* convert to the generic execution format and reuse `GENERIC_ADAPTER`. Rejected because that adapter is bound to `AccountType.GENERIC`, uses ID-strategy locking and `generic:` IDs, and would add a third format to keep in sync.

### D2 — Account binding enforces the 1:1 link on every import
`account_binding.bind()` rejects a payload with `ImportAccountMismatchError` in two cases:
- its `snaptrade_account_id` differs from the account's decrypted `snaptrade_account_id` property;
- the account has no such property.

This guards file uploads as well as sync.

### D3 — HTTP client: httpx with our own signing, no SDK
`app/utils/snaptrade_client.py` (analogous to `schwab_client.py`) has:
- `SnapTradeClient(client_id, consumer_key)`
- the methods `list_accounts()`, `get_authorization(id)`, `list_authorizations()`, `get_transactions(account_id, start, end)` (paginated), `get_orders(account_id, days=90)`, `login_url(reconnect=None)`.

Signing follows the documented algorithm with a byte-exact canonical JSON string:
- `json.dumps(sort_keys=True, separators=(",",":"))`;
- `content=None` for GET or an empty body;
- the query string is signed exactly as sent;
- the base URL is `https://api.snaptrade.com`, with root paths.

*Alternative:* the `snaptrade-python-sdk` package. Rejected because it adds a sync-first generated dependency surface to an async-only backend, and we need only six calls.

### D4 — Rate limiting and pagination
- **Pages.** `limit=1000`, `offset += limit` while `offset < total`.
- **Throttle.** An in-process async limiter per `(client_id, snaptrade_account_id)` spaces calls to at most 10 per rolling 60 s.
- **On `429`.** Sleep for `X-RateLimit-Account-Reset` (or `X-RateLimit-Reset`, else exponential backoff with jitter: 2 s, 4 s, 8 s). Retry at most 3 times, and cap the total wait per sync at 90 s. After that, raise `UpstreamServiceUnavailableError`, which the route maps to HTTP 503.
- **5xx and timeouts.** Same retry, then 503.

A typical sync needs 1 authorization check plus ⌈n/1000⌉ pages, so it stays well under the limit.

### D5 — Authorization check before fetch; structured error
Disabled connections still return stale cached data. `fetch()` therefore first calls `GET /authorizations/{snaptrade_authorization_id}`. In two cases it raises the new `BrokerReauthorizationRequiredError(ConfigurationError)` with `code="SNAPTRADE_AUTHORIZATION_EXPIRED"` and `authorization_id`:
- `disabled == true`;
- a `402` with code `3003` or `3019` on any call.

If `GET /authorizations/{snaptrade_authorization_id}` returns `404` (connection deleted in the SnapTrade Dashboard), `fetch()` raises `ConfigurationError` (HTTP 400) explaining that the brokerage connection no longer exists and instructing the user to connect or re-link in Account Settings rather than attempting `reconnect=<deleted_id>`.

`api/v1/broker.py` (sync) and `api/v1/accounts.py` (test-connection) catch `BrokerReauthorizationRequiredError` before `ConfigurationError` and return HTTP 409 with `detail={"code", "message", "authorization_id"}`, following the `users.py` precedent of `{code, message}`. The exception class is broker-neutral so Schwab can adopt it later. Pipeline semantics stay unchanged.

### D6 — Credentials: per-account `AccountProperty`, consumer key write-only
**Storage.** `snaptrade_client_id` and `snaptrade_consumer_key` are stored like the IBKR and Schwab credentials: Fernet-encrypted `AccountProperty` rows, written through the existing account create/PATCH `properties` path. No new table is needed. User deletion cascades through the account.

**The consumer key never leaves the backend.** `GET …/accounts/{id}/credentials` currently returns *all* properties decrypted (except `GENERIC_ID_STRATEGY_KEY`). It gains:
- a broker-neutral `WRITE_ONLY_PROPERTY_KEYS` set (`snaptrade_consumer_key`), omitted from `properties` and reported via `AccountCredentialsRead.stored_write_only_keys: list[str]` (e.g. `["snaptrade_consumer_key"]`; `[]` for IBKR/Schwab, leaving `properties` unchanged for existing brokers);
- exclusion of internal/system and link property keys (`GENERIC_ID_STRATEGY_KEY`, `snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`, `snaptrade_bound_account_id`) from `properties` so the edit modal never loads or re-submits them on `PATCH`.

On `PATCH`, `AccountService.update_account` ignores blank/whitespace values for `WRITE_ONLY_PROPERTY_KEYS`, preserving the stored secret even on direct API calls. For `SNAPTRADE` accounts, non-null `account_number` on `AccountCreate`/`AccountUpdate` and any `type` change to or from `SNAPTRADE` are rejected with HTTP 422.

**Validation.** Before an account is created or its credentials are changed, the user validates them with "Test Connection" / "Load sub-accounts". `SnapTradeConnection.test()` calls SnapTrade's account list.

**Credential reuse on account creation.** To avoid re-entering the Personal API key when adding further SnapTrade accounts (especially since `snaptrade_consumer_key` is write-only):
- `AccountCreate` gains an optional `copy_credentials_from_account_id: uuid.UUID | None = None`.
- Schema validation (`@model_validator` in `AccountCreate`) rejects with HTTP 422 if `copy_credentials_from_account_id` is set when `type != AccountType.SNAPTRADE` or when `properties` is non-empty (mutually exclusive to avoid ambiguous precedence).
- In `AccountService.create_account`, before creating the new account row, the service loads the source account via `get_by_id_with_properties(source_id, user_id, portfolio_id=None)` (cross-portfolio within the same user):
  - Missing or owned by another user → `AccountNotFoundError` → HTTP 404.
  - Source `type != AccountType.SNAPTRADE` → `ConfigurationError` → HTTP 422.
  - Source missing a non-blank, decryptable `snaptrade_client_id` or `snaptrade_consumer_key` → `ConfigurationError` → HTTP 422 (nothing persisted).
- Copies ONLY `snaptrade_client_id` and `snaptrade_consumer_key`, decrypting and re-encrypting them with fresh Fernet ciphertexts on the new account in the same transaction. Link/internal properties (`snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`, `snaptrade_bound_account_id`), `account_number`, and `settings` are NEVER copied; the new account starts unlinked (`has_api_keys=False`, `snaptrade_link=None`).
- `app/api/v1/accounts.py` `create_account` catches `AccountNotFoundError` (404) and `ConfigurationError` (422), matching `update_account`.

*Alternative considered:* a user-level credentials table. It would hold one key per user, offer central rotation and an Integrations tab. Rejected by the product decision: no schema change beyond the enum value. Trade-off: creating additional SnapTrade accounts can reuse/copy the stored key server-side without re-entering it, while key rotation still has to be applied per account.

### D7 — Account link without new columns
| Data | Storage |
|---|---|
| `snaptrade_account_id` | `AccountProperty` (encrypted) |
| `snaptrade_authorization_id` | `AccountProperty` (encrypted) |
| `snaptrade_institution_name` | `AccountProperty` (encrypted) |
| `snaptrade_bound_account_id` | `AccountProperty` (encrypted, internal origin marker retained across unlink while trades/raws exist) |
| broker account number | existing `accounts.account_number` (raw SnapTrade `number`, truncated to max 50 chars / `ACCOUNT_NUMBER_MAX_LENGTH`) |
| last sync | `accounts.settings.snaptrade_last_sync_at` (new optional field on `AccountSettings`, ISO-8601 UTC) |

`AccountRepository.update_settings` currently overwrites the entire JSONB column and calls `model_dump()` without JSON serialization; it must be updated to merge partial updates (`exclude_unset=True`, `mode="json"` so `AwareDatetime` serializes cleanly), ensuring a frontend `PATCH` of `sync_days` keeps `snaptrade_last_sync_at` and vice versa.

**1:1 enforcement without a DB index.** Fernet ciphertexts are non-deterministic, so no index on them can enforce uniqueness. Instead `SnapTradeLinkService.link()` does the following:
1. Lock the user's `SNAPTRADE` accounts (including deactivated `is_active=false` accounts) with `SELECT … FOR UPDATE`.
2. Decrypt their `snaptrade_account_id` (and check whether the target account already has trades or `broker_raw_transactions`).
3. Reject a duplicate link on another account (even if `is_active=false`) with HTTP 409.
4. If the target account already has trades or `broker_raw_transactions`, allow linking only to the same `snaptrade_account_id` recorded in `snaptrade_bound_account_id`; reject switching to a different `snaptrade_account_id` with HTTP 409 (preventing two brokerage accounts from mixing in one FIFO ledger — user should archive the old account for journal history and create a new account, or deliberately run "Clear All Trades").
5. Write the active link properties (`snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`), `snaptrade_bound_account_id`, and `accounts.account_number` (raw `number` truncated to max 50 chars) in the same transaction.

The lock serializes concurrent link requests of the same user. `account_binding` re-checks `snaptrade_account_id` on every import (D2), so even manual property tampering cannot import another sub-account's data into the account.

**Unlink, Reconnect & Clear All Trades lifecycle:**
- **Reconnect** runs via Connection Portal (`reconnect=<authorizationId>`) without unlinking — trades and journal entries are never touched.
- **`unlink()`** removes the 3 active link properties (`snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`), clears `accounts.account_number = None` and `settings.snaptrade_last_sync_at = None`, and preserves credentials, trades, journal entries, and `snaptrade_bound_account_id` (so an accidental unlink can be re-linked to the same sub-account with 100% of journal entries, notes, ratings, playbooks, tags, and attachments intact).
- **`clear_account_trades()`** resets `settings.snaptrade_last_sync_at = None` and deletes `snaptrade_bound_account_id` alongside clearing trades, executions, and raw transactions.

**Source of the metadata.** The link endpoint re-fetches the sub-account from SnapTrade to fill the metadata. The ID is never taken unchecked from the client. Only accounts of type `snaptrade` may be linked; any other type gets 422.

**Last sync timestamp.** `snaptrade_last_sync_at` is set in `fetch()` after a successful fetch. It is committed together with the import by the request session, or rolled back on failure.

`AccountRead` gains an optional, non-secret `snaptrade_link: {snaptrade_account_id, authorization_id, institution_name} | null`, decrypted in the service.

*Alternative considered:* dedicated `snaptrade_*` columns with a partial unique index. Rejected for the same reason as in D6. The cost is uniqueness enforced by the service instead of the DB.

### D8 — Transaction mapping (parser)
**Trade types.** Matched case-insensitively:

| SnapTrade `type` | `direction` | `open_close` | `pnl` |
|---|---|---|---|
| `BUY` | LONG | `None` | `None` |
| `SELL` | SHORT | `C` | `0` |
| `SELL_SHORT` | SHORT | `O` | `None` |
| `BUY_TO_COVER` | LONG | `C` | `0` |
| `BUY_TO_OPEN` | LONG | `O` | `None` |
| `SELL_TO_OPEN` | SHORT | `O` | `None` |
| `BUY_TO_CLOSE` | LONG | `C` | `0` |
| `SELL_TO_CLOSE` | SHORT | `C` | `0` |
| `OPTIONEXPIRATION` / `OPTIONASSIGNMENT` / `OPTIONEXERCISE` | from `units` sign: `units < 0` → SHORT (long removed), `units > 0` → LONG (short removed) | `C` | `0` |

- **Why `SELL` sets `open_close='C'` and `pnl=0`:** `aggregator.py` remains untouched (preventing regressions for IBKR/Schwab/Generic) and only computes `matched_pnl` / `matched_net_pnl` when `exec_trade.pnl is not None`. Mapping `SELL` as a closing leg ensures stock round trips compute P&L across both full-history and incremental syncs, and turns pre-window stock sells into clean orphan closes rather than phantom shorts.
- **Lifecycle rows** use `price=0` and `commission=|fee|` when `fee` is present, else `0`. If `units` is 0 or missing, the row is skipped with a warning. When `date` is date-only or exact midnight UTC (`00:00:00`), `executed_at` is normalized to `23:59:59Z` of that date so same-day/0DTE expirations or assignments sort after intraday opens in FIFO (the D9 fallback fingerprint still hashes the raw `date` string).
- **`pnl=0`** marks a closing leg for `aggregator.py`, as the generic and Schwab parsers do.

**Field mapping:**
- `quantity=|units|`, `price=|price|`, `commission=|fee|`, `net_cash=amount`.
- `executed_at=date` (aware UTC). For untimed (`00:00:00Z` / date-only) non-lifecycle transactions, if `orders` are present in the envelope, the parser enriches `executed_at` 1:1 from matching executed order fills (`time_executed`, never `time_placed`) using normalized symbol, direction, quantity, UTC or `America/New_York` date, and tiered price tolerance (`0.0001`, then `0.01`, else single priceless match). If no order matches, untimed closing legs (`open_close='C'`) fall back to `+1 second` (`00:00:01Z`) so same-day closes sort after untimed opens despite UUID tie-breaking. `currency=priced_in.code`.
- `order_id=None`: SnapTrade has no order grouping, so there is no combo detection.
- `raw_data` holds the original object.

**Instruments**, by `instrument.kind`:
- `stock`, `etf`, `adr`, `cef`, `preferred_stock`, `mutualfund` → `EQUITY`, with `symbol=instrument.symbol`.
- `option` → `OPTION`:
  - `symbol` is the OCC symbol (normalized uppercase, as the Schwab parser keeps it). `conid=None`, so the FIFO key `(symbol, None, OPTION)` is stable and independent of SnapTrade IDs.
  - `strike` and `expiry` come from the instrument fields. `option_type` is `C`/`P`.
  - `multiplier=int(instrument.multiplier)`, so mini options are 10.
- Any other kind, a null instrument on a trade type, or a non-fiat `priced_in` → the row is skipped with a warning.

**Non-trade types** are skipped silently, consistent with IBKR and Schwab cash filtering. This also keeps them out of the sync result's error list: `DIVIDEND`, `SUBSTITUTE_DIVIDEND`, `CAPITAL_GAINS_*`, `REI`, `STOCK_DIVIDEND`, `CONTRIBUTION`, `WITHDRAWAL`, `INTEREST`, `FEE`, `TAX`, `TRANSFER`, `EXTERNAL_ASSET_TRANSFER_*`, `ADJUSTMENT`.

**`SPLIT`** produces one warning per symbol and date: "split detected — add a corporate action manually". An unknown `type` produces a warning with the type name.

### D9 — Raw identity and idempotency
- **Native id.** `snaptrade:{transaction_id}` when `transaction_id` is present.
- **Fallback.** Otherwise `snaptrade:f:{sha256(canonical(date,type,symbol,units,price,amount,fee))[:32]}:{ordinal}`. The ordinal counts duplicates within the payload, in payload order after a stable sort by those fields.
- **Scoping.** `account_scoped_identity=True` scopes the final ID to `{user}:snaptrade:{account}:…`. Overlapping windows therefore dedupe through the existing `ON CONFLICT DO NOTHING`.
- **Fallback caveat.** The fingerprint is deterministic only as long as SnapTrade returns the same fields. See Risks.

### D10 — Sync window
`SnapTradeRemoteSync.fetch()` ignores `window.days`: when `SyncWindow.from_date` (`YYYYMMDD`) is provided it becomes `startDate`, and when `from_date` is `None` it **always** omits `startDate` (full available history), even if `snaptrade_last_sync_at` is set. `endDate` is always today: backfill only needs a start, and SnapTrade data has a one-day delay.

The frontend uses a simple optional `<input type="date">` (no IBKR presets or "Save as default") and prefills the start date:
- with `settings.snaptrade_last_sync_at` minus 3 days, when present (accounting for SnapTrade's 1-day refresh lag and weekend/timezone settlement);
- otherwise empty, which means full history. SnapTrade then defaults to the earliest transaction, and clearing the input anytime triggers a full-history re-sync.

A full-history first sync is recommended (`ImportCapability` for `snaptrade` is `{syncParam: { kind: "fromDate" }, maxWindowDays: 0}` — no max window).

### D11 — Endpoints
Credentials are resolved the same way as for the existing test-connection route (`resolve_property`): non-blank values supplied in the request win, otherwise the stored properties of `account_id` are used. When resolving by `account_id` on `POST …/snaptrade/sub-accounts` and `POST …/snaptrade/portal-url`, the service looks up `account_id` across all portfolios owned by `current_user.id` (`portfolio_id=None`), returning HTTP 404 if missing or foreign and HTTP 422 if the referenced account is not of type `SNAPTRADE`. The new routes live in `app/api/v1/accounts.py`, backed by `SnapTradeLinkService`:

- `GET /api/v1/portfolios/{pid}/accounts/snaptrade/credential-sources`
  - Returns `list[SnapTradeCredentialSource]` (`account_id`, `account_name`, `portfolio_id`, `portfolio_name`, `client_id`, `is_active`) for all `SNAPTRADE` accounts owned by the caller across all portfolios (active and inactive, linked and unlinked) that have both non-blank decryptable `snaptrade_client_id` and `snaptrade_consumer_key` stored.
  - Ordered active-first (`is_active DESC`), then `created_at ASC`.
  - Never returns `snaptrade_consumer_key`; unreadable entries are skipped with a safe warning (account ID only).
- `POST /api/v1/portfolios/{pid}/accounts/snaptrade/sub-accounts`
  - Body: `{properties?, account_id?}`.
  - Returns the sub-accounts with `snaptrade_account_id`, `authorization_id`, `institution_name`, `name`, `number_masked`, `authorization_disabled`, `linked_account_id`, `linked_account_name`, and `linked_portfolio_name` (the caller's own accounts only, across all portfolios).
  - It is a POST because secrets may travel in the body.
- `POST /api/v1/portfolios/{pid}/accounts/snaptrade/portal-url`
  - Body: `{properties?, account_id?, reconnect_authorization_id?}`.
  - Returns `{redirect_uri}`.
- `PUT /api/v1/portfolios/{pid}/accounts/{aid}/snaptrade-link` with body `{snaptrade_account_id}`, and `DELETE` on the same path.

Audit events `account.snaptrade_linked` and `account.snaptrade_unlinked` are emitted. Key material is never logged.

**Existing schemas and services that change:**
- `has_api_keys` for `snaptrade` = both credential properties present **and** `snaptrade_account_id` present.
- `BrokerConnectionTestRequest.type` is widened to include `snaptrade`.
- `AccountCreate.copy_credentials_from_account_id`, `SnapTradeCredentialSource`, `AccountSettings.snaptrade_last_sync_at`, `AccountRead.snaptrade_link`, and `AccountCredentialsRead.stored_write_only_keys` are added.
- The descriptions of `ImportResult.broker` and `AccountRead.type` are updated.

### D12 — Frontend
No new Settings tab. Everything lives in the existing account modals, like IBKR.

- **Create modal.**
  - The `snaptrade` type sets `CREDENTIAL_FIELDS = [snaptrade_client_id, snaptrade_consumer_key (password)]` and hides/omits `account_number`.
  - A hint points to the free Personal key on the SnapTrade Dashboard and to the self-hosted scope.
  - When `type === "snaptrade"`, the modal fetches `GET …/snaptrade/credential-sources`. If one or more sources exist, it offers a mode toggle inside API Credentials: **"Reuse key from existing SnapTrade account"** (dropdown showing `<account_name> (<portfolio_name>) — <client_id>`, with `(Inactive)` suffix when inactive) vs **"Enter new API key"** (standard Client ID + Consumer Key inputs). If no sources exist (or on fetch error), it falls back seamlessly to manual entry.
  - In reuse mode:
    - "Load sub-accounts" and "Connect brokerage" pass `{account_id: selectedSource.account_id}` to the target portfolio's SnapTrade endpoints.
    - "Test Connection" calls `POST /api/v1/portfolios/${selectedSource.portfolio_id}/accounts/test-connection` with `{type: "snaptrade", account_id: selectedSource.account_id}` (keeping `BrokerService.test_connection`'s existing portfolio-scoping untouched).
    - Submit sends `copy_credentials_from_account_id: selectedSource.account_id` (and omits `properties`), then optionally calls `PUT …/snaptrade-link`.
  - Switching credential mode or source account clears any previously loaded sub-accounts, selected sub-account, and test-connection result; once `createdAccountId` is set after a partial link failure, credential mode and inputs are locked so retrying submit only retries `PUT …/snaptrade-link`.
  - Optional "Load sub-accounts" (`sub-accounts` with the entered properties or `account_id`) feeds a picker. Already linked entries are disabled and labelled `"linked to <name>"` (plus portfolio name if in another portfolio). Users may also create an unlinked SnapTrade account and link later.
  - A "Connect brokerage" button opens `redirect_uri` from `portal-url` in a new tab (`noopener,noreferrer`, no `customRedirect`), with a short hint to close the tab and click "Load sub-accounts".
  - Submit creates the account with the properties (or `copy_credentials_from_account_id`), then calls `PUT …/snaptrade-link` if a sub-account was selected. It stores `createdAccountId` in state so if `PUT …/snaptrade-link` fails, retrying submit only retries the link call instead of creating a duplicate account.
- **Edit modal.**
  - Omits `account_number` and `type` changes for `snaptrade`. The Consumer Key field is empty and shows "stored" when `stored_write_only_keys` includes `snaptrade_consumer_key`.
  - A new `SnapTradeLinkSection` auto-fetches live status on mount when linked via `POST …/snaptrade/sub-accounts` (`{account_id}`, `staleTime: 60_000`, `retry: false`), falling back gracefully to `"Status unavailable"` with a manual refresh button on error/rate-limit without blocking the modal. Shows institution, number, authorization status, change link, unlink (noting trades & journal stay intact), and Reconnect (new tab via `portal-url` with `authorization_id`, no `customRedirect`).
- **Import page.**
  - The `snaptrade` branch offers the sync tab only, with an optional clearable `<input type="date">` prefilled from D10 (no IBKR presets or "Save as default"), and reuses `SyncResultPanel` unchanged.
  - If HTTP 409 comes back with `code === "SNAPTRADE_AUTHORIZATION_EXPIRED"`, the page shows a dashed warning callout with a "Reconnect brokerage" button opening the portal URL in a new tab (`noopener,noreferrer`) and a hint to retry sync afterwards.
  - If the account is unlinked or has no keys, the page shows a warning with a link to the account settings.
- **Shared maps.** `PortfoliosBrokersHub`, `TYPE_LABEL`, `ACCOUNT_ACCEPT` etc. gain `snaptrade`.
- **Design rules.** `docs/DESIGN.md` applies throughout: semantic tokens, solid-amber CTA, `font-mono tabular-nums`, no blur.

## Risks / Trade-offs

- **Personal key ToS.** SnapTrade intends Personal keys for one's own accounts, not for distribution to other apps. → Document as supported for self-hosted / own-instance use.
- **Key duplicated per account.** The same Personal key is stored on every SnapTrade account, and rotation has to be repeated per account. → Accepted (decision: no schema change). Adding further SnapTrade accounts avoids re-typing via `copy_credentials_from_account_id`, while rotating a key still requires updating each SnapTrade account in the edit modal.
- **1:1 enforced by the service only.** → Row lock on all the user's SnapTrade accounts (including inactive ones) during link, plus the import-time binding check (D2). Generic CRUD rejects link/internal property keys (including `snaptrade_bound_account_id`), `account_number` on `SNAPTRADE`, and `type` changes to/from `SNAPTRADE` with HTTP 422.
- **Plain `SELL` mapped as a closing leg (`pnl=0`).** Because `aggregator.py` stays untouched, if a brokerage via SnapTrade mislabels a short equity open as plain `SELL` instead of `SELL_SHORT`, it will be treated as an orphan long close. → Verify short-equity labels with Task 1.1 fixtures; option trades arrive as `*_TO_OPEN`/`*_TO_CLOSE` where the broker provides it.
- **`transaction_id` may be null, and SnapTrade IDs can change on delete/re-add.** → Fingerprint fallback; dedup is best-effort then. Note: **do not** casually recommend "Clear All Trades" when journal history exists, because `clear_account_trades()` permanently deletes all journal entries, trade notes, ratings, playbooks, tags, and attachments — recommend archiving/deactivating the old account and creating a new account instead, reserving "Clear All Trades + full re-sync" for disposable/unannotated accounts.
- **Assignment/exercise stock leg.** It is undocumented whether SnapTrade emits it. → v1 maps the option close only and verifies with fixtures (Open Questions).
- **No order grouping.** Multi-leg orders are not grouped as combos. → Accepted for v1.
- **The rate limiter is in-process only.** → `429` handling with the Reset headers is the backstop. Syncs are user-triggered.
- **Data freshness.** Data lags by one day. → Explained in the UI hint and the docs.
- **Futures and crypto are skipped.** → Warnings make it visible.

## Migration Plan

1. One Alembic revision on the current head (`d885188dc385`): `ALTER TYPE accounttype ADD VALUE IF NOT EXISTS 'snaptrade'` inside `autocommit_block()`. The downgrade is a no-op, following the `generic` precedent. No tables and no columns.
2. No data backfill. The feature is inert until a SnapTrade account is created.
3. Rollback: revert the app. Existing `snaptrade` accounts remain but cannot sync.

## Open Questions

- Does SnapTrade emit a separate stock `BUY`/`SELL` transaction for `OPTIONASSIGNMENT`/`OPTIONEXERCISE` (Schwab and IBKR via SnapTrade), and do those brokers emit `SELL_SHORT`/`BUY_TO_COVER` vs plain `SELL`/`BUY` for short equities? This needs one real or sandbox fixture per broker. If an underlying stock leg is missing, add a follow-up for synthesized underlying legs at strike.
- Does `transactions` for IBKR or Schwab populate `transaction_id` reliably? This decides how often the fingerprint fallback is used.
