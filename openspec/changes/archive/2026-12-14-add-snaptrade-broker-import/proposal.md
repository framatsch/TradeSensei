## Why

TradeSensei imports trades from IBKR, Schwab and a generic file format only. Brokers without a native adapter need manual file conversion. SnapTrade aggregates many brokerages (including Schwab and IBKR) behind one read API. With it, a user can sync any connected brokerage account through the existing unified import pipeline instead of TradeSensei maintaining one adapter per broker.

## What Changes

- **New broker adapter `snaptrade`.** `BrokerType.SNAPTRADE` and `AccountType.SNAPTRADE`, in `app/services/brokers/snaptrade/`, registered in `registry.py`. Its capabilities:
  - `remote_sync` fetches the account's transaction history from SnapTrade (`GET /accounts/{accountId}/transactions`), paginated and rate-limit aware, and passes the JSON payload on unchanged.
  - `file_import` parses that payload into `BrokerRawTransactionCreate`.
  - `account_binding` enforces that the payload belongs to the linked SnapTrade sub-account.
  - `connection` validates the credentials.

  Everything still terminates in `ImportService.import_trades()`. There are no changes to `ImportService`, `aggregator.py`, `BrokerService.sync_account` or the upload route.
- **Personal API key, BYOK, stored per account.** The user enters their own SnapTrade `client_id` and `consumer_key` on each SnapTrade account. Like IBKR and Schwab credentials, they are stored as encrypted `AccountProperty` rows. The `consumer_key` is write-only: `GET .../credentials` omits `snaptrade_consumer_key` (reporting `stored_write_only_keys`) as well as internal/link properties, and `PATCH` ignores blank write-only values. When creating additional `SNAPTRADE` accounts, the user may alternatively copy `snaptrade_client_id` and `snaptrade_consumer_key` server-side from an existing owned `SNAPTRADE` account across any portfolio (`copy_credentials_from_account_id`), without exposing `snaptrade_consumer_key` to the client. On `SNAPTRADE` accounts, client-supplied `account_number` and `type` changes to/from `SNAPTRADE` are rejected with HTTP 422. The documentation states that SnapTrade Personal keys are intended for self-hosted, own-account use.
- **Strict 1:1 account link without schema change.** A `snaptrade` account is bound to at most one SnapTrade sub-account per user (including deactivated accounts until unlinked or deleted).
  - The link data (`snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`) and an internal origin marker (`snaptrade_bound_account_id`) are stored as `AccountProperty` rows.
  - The broker's raw account number (truncated to max 50 characters) goes into the existing `account_number` column.
  - The last sync timestamp goes into `accounts.settings` (`snaptrade_last_sync_at`, merged via `update_settings`).
  - Uniqueness per user is enforced by the link service under a row lock and re-checked on every import.
  - Unlink clears active link properties, `account_number`, and `snaptrade_last_sync_at` while keeping trades, journal entries, and `snaptrade_bound_account_id` intact so re-linking the same sub-account preserves journal history; switching to a different sub-account while trades/raw transactions exist returns HTTP 409. `clear_account_trades()` resets `snaptrade_last_sync_at` and removes `snaptrade_bound_account_id`.
- **Transaction mapping.**
  - Stock, ETF and option trades are mapped, including `BUY_TO_OPEN` / `…_TO_CLOSE`, `SELL_SHORT` (`O`, `pnl=None`), `BUY_TO_COVER` (`C`, `pnl=0`), and plain `SELL` mapped as a closing leg (`open_close='C'`, `pnl=0`) so FIFO computes P&L without modifying `aggregator.py`.
  - `OPTIONEXPIRATION`, `OPTIONASSIGNMENT` and `OPTIONEXERCISE` become price-0 closing legs preserving `|fee|` when present and normalizing date-only or midnight UTC timestamps to `23:59:59Z`.
  - Cash flows are skipped. `SPLIT` produces a warning asking for a manual corporate action.
  - Account-scoped raw IDs use `transaction_id`, with a deterministic fingerprint fallback.
- **Expired or deleted brokerage connection.** Disabled/402 authorizations fail sync with HTTP 409 and structured error code `SNAPTRADE_AUTHORIZATION_EXPIRED`, and the UI opens a SnapTrade Connection Portal reconnect link in a new tab (no `customRedirect`). Deleted authorizations (`404`) fail sync with HTTP 400 instructing the user to connect/re-link in Account Settings.
- **New REST endpoints** under `/api/v1/portfolios/{portfolio_id}/accounts/`:
  - `GET snaptrade/credential-sources`: lists the caller's existing `SNAPTRADE` accounts with complete stored credentials across all portfolios, returning `account_id`, `account_name`, `portfolio_id`, `portfolio_name`, `client_id`, and `is_active` (never `consumer_key`).
  - `snaptrade/sub-accounts`: discovery, with credentials supplied in the request or stored on an owned `account_id` from any of the caller's portfolios (including `linked_account_name` and `linked_portfolio_name` for own accounts across portfolios).
  - `snaptrade/portal-url`: accepts supplied credentials or an owned `account_id` from any of the caller's portfolios.
  - `{account_id}/snaptrade-link`: PUT / DELETE.

  The sync reuses the existing `POST /api/v1/broker/sync/{account_id}`.
- **Frontend.**
  - Create and edit modals: a SnapTrade account type (without an editable `account_number` input) with credential fields (plus optional server-side credential reuse from an existing SnapTrade account when one is available, falling back to manual key entry), an optional "Load sub-accounts" picker (with duplicate-account protection on partial link failure), live authorization status check on mount in the edit modal, link/unlink controls, and new-tab portal connect/reconnect.
  - Import page: a SnapTrade sync branch with an optional clearable start-date input (prefilled from `snaptrade_last_sync_at - 3 days`, empty = full history) that reuses `SyncResultPanel`, plus a call to action for an expired authorization.
- **Migration.** A single Alembic migration that only adds the `accounttype` enum value `snaptrade`. No new tables or columns.

## Capabilities

### New Capabilities
- `snaptrade-integration`: per-account SnapTrade credentials (BYOK, write-only consumer key), sub-account discovery, the strict 1:1 account link, the connection portal / reconnect URL, and the matching account modal UI.
- `snaptrade-transaction-import`: SnapTrade remote sync (pagination, rate limit, authorization check) and the mapping of SnapTrade transactions into the canonical raw-execution format, including option lifecycle, skipped non-trade types, idempotency, and the Import-page sync UI.

### Modified Capabilities
- `account-management`: the accepted account types gain `SNAPTRADE`. A SnapTrade account stores the user's Personal key as encrypted account properties and is linked to one SnapTrade sub-account. Write-only credential properties are never returned by the credentials read endpoint.
- `account-centric-broker-sync`: API sync per account covers `SNAPTRADE` accounts through the same `ImportService.import_trades()` path.

## Impact

- **Backend:**
  - `app/services/brokers/`: new `snaptrade/` package, plus `contracts.py` and `registry.py`.
  - New `app/utils/snaptrade_client.py` (async httpx with request signing) and `app/utils/parsers/snaptrade_json.py`.
  - `app/models/account.py`: enum value only.
  - `app/schemas/{account,broker,imports}.py`: `AccountCreate.copy_credentials_from_account_id`, `SnapTradeCredentialSource`, `AccountSettings.snaptrade_last_sync_at`, link fields in `AccountRead`, `AccountCredentialsRead.stored_write_only_keys`, and the widened test-connection type.
  - `app/services/account_service.py`: server-side credential copying on `create_account`, write-only credential keys (`stored_write_only_keys`), internal/link key exclusion from credentials read, blank write-only preservation on PATCH, `account_number`/`type` 422 guards, and `clear_account_trades` resetting sync timestamp & bound marker.
  - `app/repositories/account_repository.py`: merge `AccountSettings` in `update_settings` (`exclude_unset=True`, `mode="json"`).
  - New `app/services/snaptrade_link_service.py`.
  - `app/api/v1/accounts.py` and `app/api/v1/broker.py`: `GET snaptrade/credential-sources`, `create_account` error mapping (`AccountNotFoundError` → 404, `ConfigurationError` → 422), and structured error mapping.
  - `app/core/exceptions.py`: a new broker reauthorization error.
- **Database:** one Alembic migration, `ALTER TYPE accounttype ADD VALUE 'snaptrade'`.
- **Frontend:**
  - `lib/types.ts` and the regenerated `lib/api`.
  - `ImportForm.tsx`, `ImportCapability.ts`.
  - `BrokerAccountCreateModal.tsx`, `BrokerAccountEditModal.tsx`, `PortfoliosBrokersHub.tsx`.
  - A new SnapTrade link section and hook.
  - `help-content.ts`.
- **Tests:**
  - Parser unit tests, client tests (signing, pagination, 429 backoff).
  - API tests: consumer key never returned, 1:1 link isolation, cross-user isolation.
  - Golden-master fixtures under `tests/fixtures/snaptrade/`.
  - An extended broker-agnostic guard.
  - Frontend RTL tests.
- **Dependencies:** none. `httpx` with the documented HMAC-SHA256 signing replaces the SnapTrade SDK.
- **Docs:** `docs/snaptrade-setup.md` (including the Personal-key / self-hosting note), the AGENTS.md broker list, and the CHANGELOG.
