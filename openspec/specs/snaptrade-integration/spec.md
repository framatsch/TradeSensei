# snaptrade-integration Specification

## Purpose
Define expected behavior for per-account SnapTrade credentials (BYOK Personal keys, write-only consumer key, server-side key copying), sub-account discovery, strict 1:1 sub-account linking and journal-preserving unlinking, Connection Portal connect/reconnect URLs, and the SnapTrade create/edit account modal UI.

## Requirements

### Requirement: Per-account SnapTrade credentials (BYOK)
A `SNAPTRADE` account SHALL store the user's SnapTrade Personal API key pair as the encrypted account properties `snaptrade_client_id` and `snaptrade_consumer_key`. The properties SHALL be written through the existing account create and update `properties` path. When creating a `SNAPTRADE` account, the user MAY alternatively supply `copy_credentials_from_account_id` referencing an existing `SNAPTRADE` account owned by the same user (in any portfolio) to copy only `snaptrade_client_id` and `snaptrade_consumer_key` server-side (re-encrypted), mutually exclusive with supplying non-empty `properties`. `GET /api/v1/portfolios/{portfolio_id}/accounts/snaptrade/credential-sources` SHALL list the requesting user's `SNAPTRADE` accounts across all portfolios that store both non-blank decryptable credential keys, returning `account_id`, `account_name`, `portfolio_id`, `portfolio_name`, `client_id`, and `is_active` (active accounts first, then creation order) without ever returning `snaptrade_consumer_key`. The `snaptrade_consumer_key` SHALL be write-only. No API response, log line or audit event SHALL contain its value. `GET /api/v1/portfolios/{portfolio_id}/accounts/{account_id}/credentials` SHALL omit write-only keys and internal/link property keys (`GENERIC_ID_STRATEGY_KEY`, `snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`, `snaptrade_bound_account_id`) from `properties`, and SHALL report stored write-only keys in `stored_write_only_keys`. On account update, blank or whitespace-only values for write-only keys SHALL be ignored in the backend so stored secrets are preserved.

#### Scenario: Creating a SnapTrade account with credentials
- **WHEN** the user creates a `SNAPTRADE` account with `properties` `snaptrade_client_id` and `snaptrade_consumer_key`
- **THEN** both values SHALL be stored encrypted as account properties

#### Scenario: Creating a SnapTrade account by copying credentials from an existing account
- **WHEN** the user creates a `SNAPTRADE` account with `copy_credentials_from_account_id` pointing to another `SNAPTRADE` account they own (even in a different portfolio) that stores both credential keys
- **THEN** the system SHALL copy only `snaptrade_client_id` and `snaptrade_consumer_key` server-side and store them re-encrypted on the new account
- **THEN** link or internal properties (`snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`, `snaptrade_bound_account_id`), `account_number`, and `settings` SHALL NOT be copied, and the new account SHALL start unlinked with `has_api_keys: false`

#### Scenario: Copying credentials from a foreign or unknown account
- **WHEN** the user creates a `SNAPTRADE` account with `copy_credentials_from_account_id` referencing an account that does not exist or belongs to another user
- **THEN** the system SHALL return HTTP 404 and SHALL NOT create an account

#### Scenario: Copying credentials with invalid source or conflicting payload
- **WHEN** the user supplies `copy_credentials_from_account_id` for a non-`SNAPTRADE` target account, alongside non-empty `properties`, pointing to a non-`SNAPTRADE` source account, or pointing to a source account missing either non-blank decryptable credential
- **THEN** the system SHALL return HTTP 422 and SHALL NOT create an account

#### Scenario: Listing SnapTrade credential sources
- **WHEN** the user calls `GET /api/v1/portfolios/{portfolio_id}/accounts/snaptrade/credential-sources`
- **THEN** the response SHALL list the caller's owned `SNAPTRADE` accounts across all portfolios that store both non-blank decryptable credentials, ordered active accounts first then by creation order, with `account_id`, `account_name`, `portfolio_id`, `portfolio_name`, `client_id`, and `is_active`
- **THEN** accounts missing either credential, unreadable accounts, and accounts of other users SHALL be excluded, and `snaptrade_consumer_key` SHALL never be returned

#### Scenario: Reading stored credentials
- **WHEN** the user calls `GET /api/v1/portfolios/{portfolio_id}/accounts/{account_id}/credentials` for a linked SnapTrade account
- **THEN** `properties` SHALL contain `snaptrade_client_id` and SHALL NOT contain `snaptrade_consumer_key` or any internal/link property keys
- **THEN** `stored_write_only_keys` SHALL include `snaptrade_consumer_key`

#### Scenario: Updating without re-entering the consumer key
- **WHEN** the user updates the account with a blank or whitespace-only `snaptrade_consumer_key`
- **THEN** the stored consumer key SHALL remain unchanged

#### Scenario: Validating credentials
- **WHEN** the user runs the connection test with type `snaptrade` and a key pair that SnapTrade rejects
- **THEN** the system SHALL return HTTP 400 and SHALL NOT persist anything

### Requirement: SnapTrade sub-account discovery
The system SHALL list all SnapTrade sub-accounts reachable with a key pair. The key pair SHALL be either supplied in the request or loaded from a stored `SNAPTRADE` account owned by the requesting user across any portfolio (returning HTTP 404 for unknown or foreign accounts and HTTP 422 if the account is not of type `SNAPTRADE`). Each entry SHALL include `snaptrade_account_id`, `authorization_id`, `institution_name`, `name`, `number_masked` and `authorization_disabled`. Each entry SHALL also include `linked_account_id`, `linked_account_name`, and `linked_portfolio_name` for the requesting user's account already linked to that sub-account across any portfolio, or `null`.

#### Scenario: Discovery with supplied credentials
- **WHEN** the user calls `POST /api/v1/portfolios/{portfolio_id}/accounts/snaptrade/sub-accounts` with `properties` containing a valid key pair
- **THEN** the system SHALL return every sub-account from SnapTrade with the fields above

#### Scenario: Discovery with stored credentials
- **WHEN** the user calls the endpoint with only `account_id` of their SnapTrade account
- **THEN** the system SHALL use that account's stored key pair

#### Scenario: Discovery with stored credentials from another portfolio
- **WHEN** the user calls `POST /api/v1/portfolios/{portfolio_id}/accounts/snaptrade/sub-accounts` with `account_id` of a `SNAPTRADE` account they own in a different portfolio
- **THEN** the system SHALL load that account's stored key pair and return the SnapTrade sub-accounts

#### Scenario: Discovery with a non-SnapTrade account_id
- **WHEN** the user calls the endpoint with an `account_id` whose type is not `SNAPTRADE`
- **THEN** the system SHALL return HTTP 422

#### Scenario: Discovery for another user's account
- **WHEN** the user supplies an `account_id` that belongs to another user
- **THEN** the system SHALL return HTTP 404

#### Scenario: Linked flag across portfolios
- **WHEN** a sub-account is linked to one of the requesting user's accounts (even in a different portfolio or inactive)
- **THEN** its entry SHALL carry that account's ID in `linked_account_id`, name in `linked_account_name`, and portfolio name in `linked_portfolio_name`, and links of other users SHALL never be revealed

### Requirement: Strict 1:1 account link
A `SNAPTRADE` account SHALL be linked to at most one SnapTrade sub-account. A sub-account SHALL be linked to at most one account per user (including deactivated accounts with `is_active: false` until unlinked or deleted). On link, the system SHALL verify that the sub-account exists for the account's stored key pair, and SHALL reject a sub-account already linked to another of the user's accounts. It SHALL serialize concurrent link requests of the same user. If the target account already has trades or raw transactions, linking to a different `snaptrade_account_id` than its recorded `snaptrade_bound_account_id` SHALL be rejected with HTTP 409, while re-linking the same `snaptrade_account_id` SHALL be allowed and SHALL preserve all trades and journal entries. The system SHALL store `snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`, and `snaptrade_bound_account_id` as encrypted account properties, and SHALL set `account_number` to SnapTrade's raw `number` (truncated to 50 characters), never from client input. Generic account create and update SHALL reject link/internal properties, non-null `account_number` on `SNAPTRADE` accounts, and `type` changes to or from `SNAPTRADE` with HTTP 422.

#### Scenario: Linking a free sub-account
- **WHEN** the user calls `PUT /api/v1/portfolios/{portfolio_id}/accounts/{account_id}/snaptrade-link` with a `snaptrade_account_id` returned for the account's credentials and not linked elsewhere
- **THEN** the active link properties, `snaptrade_bound_account_id`, and `account_number` (truncated to max 50 chars) SHALL be stored from the SnapTrade response
- **THEN** an `account.snaptrade_linked` audit event SHALL be emitted

#### Scenario: Sub-account already linked (including deactivated accounts)
- **WHEN** the requested `snaptrade_account_id` is already linked to a different account of the same user (whether active or deactivated)
- **THEN** the system SHALL return HTTP 409 and SHALL NOT change either account

#### Scenario: Switching sub-account on an account with existing trades
- **WHEN** the user attempts to link an account that already has trades or raw transactions to a different `snaptrade_account_id` than `snaptrade_bound_account_id`
- **THEN** the system SHALL return HTTP 409 and SHALL NOT change the account

#### Scenario: Re-linking the same sub-account preserves journal history
- **WHEN** an account with trades and journal entries was unlinked and the user calls `PUT …/snaptrade-link` with the same `snaptrade_account_id` matching `snaptrade_bound_account_id`
- **THEN** the link SHALL succeed and all existing trades, notes, ratings, playbooks, tags, and attachments SHALL remain intact

#### Scenario: Concurrent link requests
- **WHEN** two link requests for the same sub-account and two different accounts of one user run concurrently
- **THEN** exactly one SHALL succeed and the other SHALL return HTTP 409

#### Scenario: Unknown sub-account
- **WHEN** the requested `snaptrade_account_id` is not returned by SnapTrade for the account's credentials
- **THEN** the system SHALL return HTTP 404 and SHALL NOT change the account

#### Scenario: Linking a non-SnapTrade account
- **WHEN** the target account's type is not `SNAPTRADE`
- **THEN** the system SHALL return HTTP 422

#### Scenario: Link properties, account_number, or type change via generic update
- **WHEN** the user sends link/internal properties (`snaptrade_account_id`, `snaptrade_bound_account_id`, etc.) or non-null `account_number` on a `SNAPTRADE` create/update, or attempts to change `type` to or from `SNAPTRADE`
- **THEN** the system SHALL return HTTP 422

#### Scenario: Unlinking
- **WHEN** the user calls `DELETE …/snaptrade-link`
- **THEN** `snaptrade_account_id`, `snaptrade_authorization_id`, and `snaptrade_institution_name` SHALL be removed, `account_number` and `settings.snaptrade_last_sync_at` SHALL be cleared to `null`, and credentials, imported trades, journal entries, and `snaptrade_bound_account_id` SHALL remain unchanged

#### Scenario: Clearing all trades resets sync state and bound sub-account marker
- **WHEN** the user runs Clear All Trades on a `SNAPTRADE` account
- **THEN** `settings.snaptrade_last_sync_at` SHALL be reset to `null` and `snaptrade_bound_account_id` SHALL be removed

### Requirement: Connection portal and reconnect URL
The system SHALL generate a SnapTrade Connection Portal URL for a key pair, either supplied in the request or loaded from a stored `SNAPTRADE` account owned by the requesting user across any portfolio (returning HTTP 404 if unknown or owned by another user and HTTP 422 if the account's type is not `SNAPTRADE`). When a reconnect authorization ID is supplied, the URL SHALL open the reconnect flow for that connection instead of creating a new one. Frontend actions SHALL open the returned `redirect_uri` in a new browser tab (`noopener,noreferrer`) without a `customRedirect` callback.

#### Scenario: Reconnect URL for an expired connection
- **WHEN** the user calls `POST /api/v1/portfolios/{portfolio_id}/accounts/snaptrade/portal-url` with `account_id` and `reconnect_authorization_id`
- **THEN** the system SHALL return a `redirect_uri` obtained from SnapTrade with `reconnect` set to that ID

#### Scenario: Connect URL for a new brokerage
- **WHEN** the user calls the endpoint without `reconnect_authorization_id`
- **THEN** the system SHALL return a `redirect_uri` for connecting a new brokerage

### Requirement: SnapTrade account modal UI
The account create and edit modals SHALL offer the `SnapTrade` type, omitting any editable `account_number` field and consisting of:
- Client ID and Consumer Key inputs, with the Consumer Key as a password field, plus in the create modal when existing SnapTrade credential sources exist, a mode toggle between reusing an existing SnapTrade account's key (by `account_id`) and entering a new key pair (falling back seamlessly to manual entry when none exist, clearing loaded sub-accounts and test results on mode/source change, and locking credential controls once `createdAccountId` is set after a partial link failure);
- a hint about the free Personal key and its self-hosted scope;
- an optional "Load sub-accounts" picker and a new-tab "Connect brokerage" action (with a return hint), with duplicate-account prevention if account creation succeeds and linking fails;
- in the edit modal, a link section that automatically checks live authorization status on mount (`staleTime` 60 s, `retry: false`, falling back gracefully to "Status unavailable" + manual refresh on error) and provides change link, unlink (noting journal history stays intact), and new-tab reconnect.

All UI SHALL follow `docs/DESIGN.md`.

#### Scenario: Creating a SnapTrade account
- **WHEN** the user enters a key pair, optionally loads the sub-accounts and picks one
- **THEN** the picker SHALL show institution, name and masked number, and already linked sub-accounts SHALL be disabled and labelled with the linked account's name (and portfolio name when in another portfolio)
- **THEN** on submit the account SHALL be created with the credentials and linked to the chosen sub-account; if linking fails after creation, retrying submit SHALL only retry the link request without creating a duplicate account

#### Scenario: Creating a second SnapTrade account by reusing existing credentials
- **WHEN** the user opens the create modal while at least one owned SnapTrade account already stores complete credentials, chooses "Reuse key from existing SnapTrade account", selects a source account, loads sub-accounts via `account_id`, picks an unlinked sub-account, and submits
- **THEN** the modal SHALL call `sub-accounts` (and `portal-url` if used) with `{account_id: selectedSource.account_id}`, test connection against `selectedSource.portfolio_id` with `{type: "snaptrade", account_id: selectedSource.account_id}`, and submit `AccountCreate` with `copy_credentials_from_account_id: selectedSource.account_id` (omitting `properties`), then link the chosen sub-account
- **THEN** switching credential mode or source account SHALL clear previously loaded sub-accounts, selected sub-account, and test results, and once `createdAccountId` is set after a partial link failure, credential controls SHALL be locked so retrying only retries `PUT …/snaptrade-link`

#### Scenario: Creating an unlinked SnapTrade account
- **WHEN** the user enters a key pair and submits without choosing a sub-account
- **THEN** the account SHALL be created unlinked with `has_api_keys: false` so the user can link it later from the edit modal

#### Scenario: Editing a linked account
- **WHEN** the user opens the edit modal of a linked SnapTrade account
- **THEN** the Consumer Key input SHALL be empty and marked as stored
- **THEN** the link section SHALL auto-fetch live status and show institution, number, and authorization status (or "Status unavailable" on error without blocking the modal), with actions to change the link, unlink and reconnect
