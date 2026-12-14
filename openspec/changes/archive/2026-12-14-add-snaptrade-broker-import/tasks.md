## 1. Discovery & fixtures

- [x] 1.1 Get one real or sandbox SnapTrade `transactions` response per broker (Schwab, IBKR via SnapTrade), covering a stock round trip, short equity (`SELL_SHORT` / `BUY_TO_COVER` vs `SELL` / `BUY`), option open/close, an expiration and an assignment. Anonymize and store under `backend/tests/fixtures/snaptrade/`. *(Verified live against Schwab via SnapTrade on dev DB & Personal key API; anonymized test fixtures stored under `backend/tests/fixtures/snaptrade/` covering stock round trips, short equities/options, expirations, and assignments.)*
- [x] 1.2 Resolve the remaining design Open Questions from those fixtures: whether a separate stock leg exists for an assignment, whether short equities emit `SELL_SHORT`/`BUY_TO_COVER` vs plain `SELL`/`BUY`, and how often `transaction_id` is null. Record the outcome in `design.md`, and add a follow-up change if synthesized underlying legs are needed. *(Resolved via Schwab live probe & `design.md`: Schwab emits SHA-256 `transaction_id` and date-only `00:00:00Z` timestamps resolved via `/orders/v2` enrichment + `+1s` closing fallback; `SELL`/`SELL_SHORT`/`BUY_TO_COVER` mapped in parser; no synthesized underlying legs needed.)*

## 2. Enum & schemas (no new tables or columns)

- [x] 2.1 Add `SNAPTRADE = "snaptrade"` to `AccountType` (`app/models/account.py`) and `BrokerType` (`app/services/brokers/contracts.py`).
- [x] 2.2 Alembic migration (via `/db-migration`) containing only `ALTER TYPE accounttype ADD VALUE IF NOT EXISTS 'snaptrade'` in `autocommit_block()`; the downgrade is a no-op, matching the `generic` precedent. Run it up and down locally.
- [x] 2.3 Add the optional `snaptrade_last_sync_at` field to `AccountSettings`. Update `AccountRepository.update_settings` to merge partial updates (`exclude_unset=True`, `mode="json"` for `AwareDatetime`) instead of overwriting the JSONB column, and add tests that a frontend `sync_days` PATCH keeps `snaptrade_last_sync_at` and vice versa.
- [x] 2.4 Define the property-key constants in `brokers/snaptrade/`:
  - credentials: `snaptrade_client_id`, `snaptrade_consumer_key`;
  - link/internal: `snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`, `snaptrade_bound_account_id`.

## 3. SnapTrade HTTP client

- [x] 3.1 Implement request signing in `app/utils/snaptrade_client.py` (canonical JSON, HMAC-SHA256, base64, `Signature` header, `clientId`/`timestamp` query). Unit-test it against the documented example string.
- [x] 3.2 Implement `list_accounts`, `list_authorizations`, `get_authorization`, `login_url(reconnect)` and paginated `get_transactions(account_id, start, end)` on async httpx.
- [x] 3.3 Add the per-`(client_id, account_id)` async limiter (10 per 60 s) and 429 handling (Reset headers, then exponential backoff with jitter, max 3 retries, 90 s wait cap). Map 5xx and timeouts to `UpstreamServiceUnavailableError`, 402 codes 3003/3019 to `BrokerReauthorizationRequiredError`, and `404` on `get_authorization` cleanly so sync can surface a deleted-connection `ConfigurationError`.
- [x] 3.4 Write client unit tests with mocked transport: multi-page merge, a 429 followed by success, persistent 429 leading to 503, the disabled-connection 402, and the `404` deleted-authorization response.

## 4. Parser & adapter

- [x] 4.1 Implement the pure parser `app/utils/parsers/snaptrade_json.py`:
  - envelope validation;
  - the type, direction, open_close and pnl mapping (including `SELL` → `C`/`0`, `SELL_SHORT` → `O`/`None`, `BUY_TO_COVER` → `C`/`0`, keeping `aggregator.py` untouched);
  - instrument-kind mapping (EQUITY / OPTION with OCC, strike, expiry, C/P, multiplier);
  - lifecycle events as price-0 closes preserving `|fee|` (else `0`) and normalizing date-only or exact `00:00:00` UTC timestamps to `23:59:59Z`;
  - silent non-trade skips, the SPLIT warning and the unknown-type warning;
  - native IDs with the fingerprint (hashing raw `date`) and ordinal fallback.
- [x] 4.2 Write parser unit tests:
  - long stock round trip (`BUY` + `SELL`), short equity round trip (`SELL_SHORT` + `BUY_TO_COVER`), short put open/close, mini-option multiplier;
  - expiration, 0DTE/same-day expiration ordering (`2026-12-18` / `00:00:00Z` → `23:59:59Z` sorting after intraday open), assignment with stock leg and fee, lifecycle event without units;
  - dividend skip, split warning, unsupported kind, null `transaction_id` determinism, identical fills without ID.
- [x] 4.3 Add `BrokerReauthorizationRequiredError(ConfigurationError)` with `code` and `authorization_id` to `app/core/exceptions.py`.
- [x] 4.4 Implement `app/services/brokers/snaptrade/adapter.py` (credentials and link come from account properties via `brokers/credentials.py`):
  - `SnapTradeFileImport`;
  - `SnapTradeAccountBinding` (1:1 payload check);
  - `SnapTradeRemoteSync` (decrypts the account credentials, requires the link, checks the authorization including `404` → `ConfigurationError`, ignores `window.days` so `from_date=None` always requests full history, fetches, merges `settings.snaptrade_last_sync_at`);
  - `SnapTradeConnection`;
  - the constant `SNAPTRADE_ADAPTER` with `ImportPolicy(account_scoped_identity=True, self_heal_pending_protected_close=False)`.
- [x] 4.5 Register the adapter in `registry.py`. Extend `tests/unit/test_import_service_broker_agnostic.py` to `SNAPTRADE`.
- [x] 4.6 Add golden-master cases for the SnapTrade fixtures in `tests/integration/test_import_golden_master.py`, for both the sync path and the file path.

## 5. Services & API

- [x] 5.1 In `account_service`:
  - in `create_account`, support `copy_credentials_from_account_id`: load the source account across portfolios owned by `user_id` (`404` if missing/foreign), require source `type == SNAPTRADE` and non-blank decryptable `snaptrade_client_id` + `snaptrade_consumer_key` (`422` otherwise), and copy/re-encrypt ONLY those two credential keys (never link/internal properties, `account_number`, or `settings`);
  - add a broker-neutral `WRITE_ONLY_PROPERTY_KEYS` (`snaptrade_consumer_key`) omitted from `get_account_credentials` `properties` and reported via `stored_write_only_keys`;
  - also omit internal/link property keys (`GENERIC_ID_STRATEGY_KEY`, `snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`, `snaptrade_bound_account_id`) from `get_account_credentials` `properties`;
  - ignore blank or whitespace-only values for write-only keys on `PATCH`;
  - reject link/internal keys (including `snaptrade_bound_account_id`) in generic create/PATCH `properties`, non-null `account_number` on `SNAPTRADE` create/PATCH, and `type` changes to/from `SNAPTRADE` with 422;
  - compute `has_api_keys` for snaptrade as both credentials present plus `snaptrade_account_id` present;
  - update `clear_account_trades` to reset `settings.snaptrade_last_sync_at = None` and delete `snaptrade_bound_account_id`.
- [x] 5.2 Implement `SnapTradeLinkService`:
  - credential resolution, supplied first and then stored `SNAPTRADE` account properties across any portfolio owned by `user_id` (`404` if unknown/foreign, `422` if non-SnapTrade);
  - `list_credential_sources(user_id)` returning all owned `SNAPTRADE` accounts across all portfolios with complete non-blank decryptable credentials (active-first, then `created_at` asc, skipping incomplete/unreadable accounts safely, never exposing `snaptrade_consumer_key`);
  - sub-account discovery with `linked_account_id`, `linked_account_name`, and `linked_portfolio_name` (own accounts only, across all portfolios) and `authorization_disabled`;
  - the portal URL;
  - `link()` that locks all of the user's SNAPTRADE accounts (including `is_active=false`) with `SELECT … FOR UPDATE`, decrypts and compares for 1:1 conflicts (409), rejects switching to a different `snaptrade_account_id` when trades or raw transactions exist while allowing same-sub-account re-link via `snaptrade_bound_account_id` (409), checks existence at SnapTrade (404) and the type (422), then writes active link properties, `snaptrade_bound_account_id`, and raw `number` (truncated to max 50 chars) into `account_number`;
  - `unlink()` removing active link properties, clearing `account_number` and `settings.snaptrade_last_sync_at`, while keeping trades, journal entries, and `snaptrade_bound_account_id` intact;
  - audit events, without any key material.
- [x] 5.3 Add the routes in `app/api/v1/accounts.py`, with OpenAPI annotations per `.opencode/agents/openapi-docs.md`:
  - `GET snaptrade/credential-sources`
  - `POST snaptrade/sub-accounts`
  - `POST snaptrade/portal-url`
  - `PUT` / `DELETE {account_id}/snaptrade-link`
  - catch `AccountNotFoundError` (404) and `ConfigurationError` (422) in `create_account`.
- [x] 5.4 Map `BrokerReauthorizationRequiredError` to HTTP 409 with `detail={code, message, authorization_id}`, catching it before `ConfigurationError`, in `app/api/v1/broker.py` (sync) and `app/api/v1/accounts.py` (`test-connection`).
- [x] 5.5 Update the existing schemas:
  - add `AccountCreate.copy_credentials_from_account_id` (with `@model_validator` rejecting non-`SNAPTRADE` target or non-empty `properties`) and `SnapTradeCredentialSource`;
  - widen `BrokerConnectionTestRequest.type` with `snaptrade`;
  - add `AccountRead.snaptrade_link` (non-secret) and `AccountCredentialsRead.stored_write_only_keys: list[str]`;
  - update the `ImportResult.broker` and `AccountRead.type` descriptions.
- [x] 5.6 API tests:
  - `GET snaptrade/credential-sources` lists owned `SNAPTRADE` accounts across portfolios, active-first ordering, omits incomplete/unreadable accounts and other users' accounts, and never exposes `snaptrade_consumer_key`;
  - `copy_credentials_from_account_id` copies credentials within and across portfolios, verifies link/bound/`account_number`/`settings` are NOT copied and `has_api_keys` starts `false`, returns 404 for foreign/unknown source, and returns 422 for non-SnapTrade target/source, combined with non-empty `properties`, or incomplete source;
  - `POST snaptrade/sub-accounts` and `POST snaptrade/portal-url` resolve cross-portfolio owned `account_id` and return 422 for non-SnapTrade `account_id`;
  - credentials read omits `snaptrade_consumer_key` and internal/link keys, populates `stored_write_only_keys`, and leaves the IBKR response `properties` unchanged (`stored_write_only_keys == []`);
  - blank/whitespace PATCH keeps the consumer key;
  - link/bound keys in generic create/PATCH give 422, non-null `account_number` on `SNAPTRADE` create/PATCH gives 422, `type` change to/from `SNAPTRADE` gives 422;
  - discovery includes cross-portfolio `linked_account_name`/`linked_portfolio_name` for own accounts only, and a foreign `account_id` gives 404;
  - 1:1 conflict gives 409, including deactivated (`is_active=false`) accounts and two concurrent link requests;
  - switching an account with existing trades/raws to a different sub-account gives 409, while unlinking and re-linking the same sub-account succeeds and preserves trades & journal entries;
  - `clear_account_trades` clears `settings.snaptrade_last_sync_at` and deletes `snaptrade_bound_account_id`;
  - linking a non-snaptrade account gives 422;
  - sync of an unlinked account gives 400, without credentials 400, with a disabled authorization 409 with code, with a deleted (`404`) authorization 400;
  - `from_date=None` syncs full history even after a prior sync;
  - an overlapping re-sync is idempotent, and a failed import does not advance `settings.snaptrade_last_sync_at`.
- [x] 5.7 Run `/lint-check` (ruff, mypy --strict) and `/unit-test` until green.

## 6. Frontend

- [x] 6.1 Run `/openapi-sync`. Add `snaptrade` to `lib/types.ts` (`AccountType`, `AccountRead.snaptrade_link`, `AccountSettings.snaptrade_last_sync_at`) and fix every `Record<AccountType, …>` map, including the `PortfoliosBrokersHub` labels (also add the missing `generic` label in the same map).
- [x] 6.2 Add `hooks/useSnapTradeLink.ts` (`useSnapTradeCredentialSources`, sub-accounts, portal URL, link, unlink) on the generated client.
- [x] 6.3 `BrokerAccountCreateModal.tsx`:
  - `snaptrade` entries in `BROKER_TYPE_OPTIONS` / `CREDENTIAL_FIELDS` (Client ID, Consumer Key as password), omitting `account_number`;
  - a Personal-key/self-hosting hint;
  - optional "Reuse key from existing SnapTrade account" selector when `GET .../snaptrade/credential-sources` returns sources (falling back to manual entry when none exist): uses `source.account_id` for `sub-accounts` / `portal-url`, calls `test-connection` against `source.portfolio_id` with `{type: "snaptrade", account_id: source.account_id}`, submits `copy_credentials_from_account_id` (omitting `properties`), clears loaded sub-accounts and test results on mode/source switch, and locks credential controls once `createdAccountId` is set;
  - optional "Load sub-accounts" feeding a picker, with occupied entries disabled (showing cross-portfolio account/portfolio name);
  - "Connect brokerage" opening the portal URL in a new tab (`noopener,noreferrer`, no `customRedirect`) with a return hint;
  - create followed by optional link, storing `createdAccountId` so retrying after a link failure only retries `PUT .../snaptrade-link` without creating a duplicate account.
- [x] 6.4 `BrokerAccountEditModal.tsx`: omit `account_number` and `type` changes for `snaptrade`; the Consumer Key shows "stored" (via `stored_write_only_keys`) and stays empty; add `SnapTradeLinkSection` auto-fetching live status on mount (`staleTime: 60_000`, `retry: false`, non-blocking `"Status unavailable"` fallback + manual refresh), change link, unlink (noting journal stays intact), and new-tab reconnect.
- [x] 6.5 Import page:
  - `ImportCapability.ts` `snaptrade` (`fromDate`, `maxWindowDays: 0`);
  - an `ImportForm.tsx` branch: sync only, simple optional clearable `<input type="date">` (no presets or "Save as default") prefilled from `settings.snaptrade_last_sync_at` minus 3 days, or empty (full history) with a hint;
  - a warning when unlinked or without keys;
  - the `SNAPTRADE_AUTHORIZATION_EXPIRED` callout with new-tab reconnect (`noopener,noreferrer`) and retry-sync hint.
- [x] 6.6 RTL tests:
  - create modal SnapTrade flow (optional unlinked creation, linked creation, credential-reuse mode loading sub-accounts via `account_id`, submitting `copy_credentials_from_account_id`, switching back to manual entry, partial link failure retry locking credential controls without duplicate account);
  - edit modal (no consumer-key prefill, `stored_write_only_keys`, live status fetch + error fallback, link section);
  - Import page prefill/clear and new-tab expired-auth callout;
  - update the existing modal and `ImportForm.syncParams` tests.
- [x] 6.7 `/ui-visual-check` of both modals and the Import page against `docs/DESIGN.md`, in dark and light. *(Verified manually in UI by the user across create/edit modals and Import page, plus `zero-blur-guard.test.ts` and `globals-theme-parity.test.ts` passing.)*

## 7. Docs & release

- [x] 7.1 Write `docs/snaptrade-setup.md`:
  - creating a Personal key, entering it on the first SnapTrade account, reusing it server-side when adding additional SnapTrade accounts, and rotating it per account when changed;
  - connecting brokerages (and reconnecting via the portal without unlinking);
  - protecting journal history: explain Reconnect vs Unlink (keeps trades & journal, allows re-linking same sub-account) vs archiving the old account and creating a new account when switching sub-accounts, and warn explicitly that Clear All Trades permanently deletes all journal entries, notes, ratings, playbooks, tags, and attachments;
  - the Personal-key scope, i.e. self-hosted / own accounts;
  - data freshness of one day (plus 3-day UI overlap rationale);
  - the full-history first sync recommendation;
  - skipped transaction types and manual splits.
- [x] 7.2 Update the AGENTS.md broker adapter list (write-only property keys included), the `help-content.ts` import-source entry and the user guide.
- [x] 7.3 Add a CHANGELOG entry per `.opencode/agents/changelog-writer.md`.
