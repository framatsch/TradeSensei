# account-management Specification

## Purpose
Define expected behavior for account creation, type specialization, encrypted account
properties, and portfolio-scoped currency inheritance.
## Requirements
### Requirement: Account Type Specialization
The system MUST require an explicit `type` upon Account creation, strictly limited to an accepted enumeration (`MANUAL`, `SCHWAB`, `IBKR`, `GENERIC`, `SNAPTRADE`). Account creation additionally MUST require a valid `portfolio_id` owned by the requesting user. The created account SHALL be linked to that portfolio, and its currency MUST be inherited from the portfolio's `base_currency`. The user SHALL NOT be prompted for currency selection. A `GENERIC` account SHALL support file import in the Trade Sensei Execution Format only and SHALL NOT require or accept broker API credentials. A `SNAPTRADE` account SHALL store the user's SnapTrade Personal key as the encrypted properties `snaptrade_client_id` and `snaptrade_consumer_key`, and SHALL be linked to at most one SnapTrade sub-account through the SnapTrade link endpoint. When creating a `SNAPTRADE` account, credentials MAY alternatively be copied server-side from an existing owned `SNAPTRADE` account via `copy_credentials_from_account_id` (mutually exclusive with non-empty `properties`; rejected with HTTP 422 on non-`SNAPTRADE` accounts). Generic create and update SHALL reject client-supplied non-null `account_number` on `SNAPTRADE` accounts and SHALL reject changing an account's `type` to or from `SNAPTRADE` with HTTP 422. Adding `SNAPTRADE` SHALL require no schema change other than the new `accounttype` enum value.

#### Scenario: Creating a new account with a valid type
- **WHEN** the user creates an account with type `SCHWAB` and a valid `portfolio_id`
- **THEN** the system SHALL save the account and assign the `SCHWAB` type
- **THEN** the account's `portfolio_id` SHALL be set to the provided value
- **THEN** the account's `currency` SHALL automatically be set to the portfolio's `base_currency`

#### Scenario: Creating a generic account
- **WHEN** the user creates an account with type `GENERIC` and a valid `portfolio_id`
- **THEN** the system SHALL save the account with type `GENERIC` and SHALL NOT require any credentials

#### Scenario: Creating a SnapTrade account
- **WHEN** the user creates an account with type `SNAPTRADE` and a valid `portfolio_id`
- **THEN** the system SHALL save the account with type `SNAPTRADE` and its encrypted `snaptrade_client_id` / `snaptrade_consumer_key` properties
- **THEN** the account's `has_api_keys` SHALL be `false` until both credential properties and a SnapTrade link exist

#### Scenario: Creating a SnapTrade account by copying credentials
- **WHEN** the user creates an account with type `SNAPTRADE`, a valid `portfolio_id`, and `copy_credentials_from_account_id` referencing an owned `SNAPTRADE` account in any portfolio
- **THEN** the system SHALL copy only `snaptrade_client_id` and `snaptrade_consumer_key` server-side onto the new account
- **THEN** the new account's `has_api_keys` SHALL remain `false` until it is linked to a SnapTrade sub-account

#### Scenario: Copying credentials rejected for non-SnapTrade accounts or with properties
- **WHEN** the user supplies `copy_credentials_from_account_id` when creating a non-`SNAPTRADE` account or alongside non-empty `properties`
- **THEN** the system SHALL return HTTP 422

#### Scenario: Creating a SnapTrade account with client account_number rejected
- **WHEN** the user creates or updates a `SNAPTRADE` account with a non-null `account_number`
- **THEN** the system SHALL return HTTP 422

#### Scenario: Changing account type to or from SNAPTRADE rejected
- **WHEN** the user attempts to change an account's `type` to or from `SNAPTRADE` via account update
- **THEN** the system SHALL return HTTP 422

#### Scenario: Creating an account without portfolio_id rejected
- **WHEN** the user creates an account without providing `portfolio_id`
- **THEN** the system SHALL return HTTP 422 Unprocessable Entity

#### Scenario: Creating an account with foreign portfolio_id rejected
- **WHEN** the user creates an account with a `portfolio_id` that belongs to another user
- **THEN** the system SHALL return HTTP 404

### Requirement: Store Encrypted Account Properties
The system MUST be able to attach multiple secure key-value properties to an account and encrypt their values symmetrically before persisting to the database.

#### Scenario: Submitting Broker Credentials during Account Creation
- **WHEN** the user creates a `SCHWAB` account and provides an `app_key` and `app_secret`
- **THEN** the system SHALL encrypt both values using Fernet symmetric encryption
- **THEN** the system SHALL persist them to the `account_properties` table linked to the account

#### Scenario: Fetching Account details masks secure properties
- **WHEN** the user retrieves an account via `GET /api/v1/portfolios/{portfolio_id}/accounts`
- **THEN** the system SHALL NOT return the plain text values of the account properties
- **THEN** the system SHALL instead return a boolean indicator or masked string (e.g., `has_api_keys: true`)

### Requirement: Danger Zone Clear-Trades Action
The account Danger Zone SHALL offer a "Clear all trades" destructive action that removes all trades for the account without deleting the account. The action SHALL be visually distinct as destructive and SHALL require an explicit confirmation affordance consistent with the account-deletion confirmation.

#### Scenario: Danger Zone exposes clear-trades
- **WHEN** a user opens the Danger Zone for an account they own
- **THEN** a "Clear all trades" action SHALL be presented alongside "Delete account"
- **THEN** the action SHALL clearly indicate it is destructive and cannot be undone

#### Scenario: Confirmation gate before clearing
- **WHEN** the user triggers "Clear all trades"
- **THEN** the user SHALL be required to confirm (acknowledgement or type-to-confirm) before the trades are deleted

#### Scenario: Account survives clear-trades
- **WHEN** the clear-trades action completes successfully
- **THEN** the account SHALL still exist and remain selectable
- **THEN** only its trades, executions, and raw transactions SHALL have been removed

### Requirement: Write-only credential properties
The credentials read endpoint SHALL NOT return the value of a property that is declared write-only (`WRITE_ONLY_PROPERTY_KEYS`, including `snaptrade_consumer_key`), and SHALL also omit internal/system and SnapTrade link property keys (`GENERIC_ID_STRATEGY_KEY`, `snaptrade_account_id`, `snaptrade_authorization_id`, `snaptrade_institution_name`, `snaptrade_bound_account_id`) from `properties`. For each write-only property that is stored, `AccountCredentialsRead.stored_write_only_keys` SHALL include that property key. A blank or whitespace-only value for a write-only property in an account update SHALL be ignored in the backend so the stored value remains unchanged.

#### Scenario: Write-only and internal properties omitted
- **WHEN** the user reads the credentials of a linked SnapTrade account that stores `snaptrade_consumer_key`
- **THEN** `properties` SHALL NOT contain `snaptrade_consumer_key` or any SnapTrade link/internal keys
- **THEN** `stored_write_only_keys` SHALL contain `snaptrade_consumer_key`

#### Scenario: Existing credentials unaffected
- **WHEN** the user reads the credentials of an IBKR account
- **THEN** `properties` SHALL be unchanged compared to before this change and `stored_write_only_keys` SHALL be empty

