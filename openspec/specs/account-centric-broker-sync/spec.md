# account-centric-broker-sync Specification

## Purpose
Define expected behavior for account-scoped broker API sync (IBKR and Schwab) and Schwab account resolution.
## Requirements
### Requirement: Execute API Sync per Account

The system MUST support initiating trade synchronization targeting a specific `account_id` utilizing the account's specific decrypted properties. Both broker syncs SHALL fetch their payload from the broker API and import it through `ImportService.import_trades()` and the shared raw-transaction FIFO pipeline — the same path as file upload — rather than through any broker-specific parsing or persistence implementation.

For `SCHWAB` accounts, the sync SHALL fetch transactions from the Schwab Transactions API using the account's stored **OAuth access token** and import them through the shared `SchwabJSONParser` + raw-transaction FIFO pipeline, rather than the legacy Orders API + `SchwabOrderNormalizer` path.

For `IBKR` accounts, the sync SHALL fetch the Flex Query XML from the IBKR Flex Web Service and import it through the shared `IBKRXMLParser` + raw-transaction FIFO pipeline. The Flex client SHALL NOT parse, aggregate, deduplicate, or persist trade data.

#### Scenario: Syncing an IBKR Account
- **WHEN** the user initiates an API sync for an account of type `IBKR`
- **THEN** the system SHALL look up the account's decrypted Flex Token and Query ID
- **THEN** the system SHALL fetch the Flex Query XML from the IBKR Flex Web Service
- **THEN** the system SHALL import that XML via `ImportService.import_trades()` with `BrokerType.IBKR`
- **THEN** the sync SHALL create raw transactions and logical executions, and link executions to their trades

#### Scenario: IBKR sync respects protected trades
- **GIVEN** a metadata-protected trade in the target account
- **WHEN** an IBKR account sync runs
- **THEN** the protected trade SHALL be isolated from the projection rebuild exactly as during a file upload
- **THEN** no sentinel orphan trade SHALL be created for a contract held by that trade
- **THEN** protection outcomes SHALL be reported in the sync result

#### Scenario: Syncing a Schwab Account
- **WHEN** the user initiates an API sync for an account of type `SCHWAB`
- **THEN** the system SHALL look up the account's decrypted `SCHWAB_ACCESS_TOKEN` (refreshing it via the stored `SCHWAB_REFRESH_TOKEN` when expired or near expiry, and persisting the rotated token)
- **THEN** the system SHALL use that access token as the Bearer credential for the Schwab accounts and Transactions API calls
- **THEN** the system SHALL fetch transactions (`types=TRADE`) from the Schwab Transactions API for the resolved account
- **THEN** the system SHALL import the fetched transactions via `ImportService.import_trades()` using `SchwabJSONParser.parse_raw()` and the raw-transaction FIFO pipeline
- **THEN** the system SHALL correctly produce `SHORT` trades for short round-trips

#### Scenario: Paginated transactions are merged
- **WHEN** the Schwab Transactions API returns results across multiple pages (next-page token or `Link` header)
- **THEN** the system SHALL iteratively fetch and concatenate all pages before importing, so no transactions are lost

#### Scenario: Date parameters formatted for the API
- **WHEN** the system builds the `startDate`/`endDate` query parameters for the Transactions API
- **THEN** it SHALL format them to the API-accepted format (`YYYY-MM-DDTHH:MM:SSZ`, without milliseconds) to avoid `400 Bad Request`

#### Scenario: Syncing without a connected Schwab account
- **WHEN** the user initiates an API sync for a `SCHWAB` account that has no stored `SCHWAB_ACCESS_TOKEN`/`SCHWAB_REFRESH_TOKEN`
- **THEN** the system SHALL return an HTTP 400 Bad Request indicating the account must be connected via the Schwab OAuth flow

#### Scenario: Syncing without valid credentials
- **WHEN** the user initiates an API sync for an account missing required `AccountProperty` records
- **THEN** the system SHALL return an HTTP 400 Bad Request indicating missing configuration

### Requirement: Schwab Sync Account Resolution
The Schwab online sync SHALL resolve the Schwab `accountHash` for the Transactions API by calling the Schwab accounts endpoint and matching against the target `Account.account_number`, applying the same matching semantics as the file-upload import.

#### Scenario: Configured account number matches a broker account
- **WHEN** the target Schwab account has `account_number` set and the accounts endpoint returns an entry whose `accountNumber` equals it
- **THEN** the system SHALL use that entry's `hashValue` to fetch transactions

#### Scenario: Configured account number does not match any broker account
- **WHEN** the target Schwab account has `account_number` set and no accounts-endpoint entry matches it
- **THEN** the system SHALL abort the sync with an error naming the configured account number and the available broker account number(s)

#### Scenario: Account number unset, single broker account
- **WHEN** the target Schwab account has no `account_number` set and the accounts endpoint returns exactly one account
- **THEN** the system SHALL use that account's `hashValue` to fetch transactions
- **THEN** the system SHALL persist that account's `accountNumber` onto the target `Account` row and emit an `account.account_number_bound` audit event

#### Scenario: Account number unset, multiple broker accounts
- **WHEN** the target Schwab account has no `account_number` set and the accounts endpoint returns more than one account
- **THEN** the system SHALL abort the sync with a message indicating multiple Schwab accounts were found, that no assignment is possible, and that the account number must be entered, listing the available account numbers

### Requirement: Sync results report protection outcomes for every broker

An account sync SHALL surface the protection counters produced by the import (`trades_protected_reconciled`, `trades_protected_skipped`, and unlinked-execution reporting) in its result, for every supported broker, so a protection-driven outcome is never silent regardless of ingestion path.

#### Scenario: IBKR sync surfaces protection counters

- **WHEN** an IBKR account sync completes
- **THEN** the sync result SHALL include the protection counters and warnings returned by the import

#### Scenario: Schwab sync surfaces protection counters

- **WHEN** a Schwab account sync completes
- **THEN** the sync result SHALL include the protection counters and warnings returned by the import

### Requirement: SnapTrade accounts sync through the unified pipeline
For `SNAPTRADE` accounts, `POST /api/v1/broker/sync/{account_id}` SHALL resolve the `snaptrade` adapter. It SHALL fetch the linked sub-account's transactions using the account's decrypted `snaptrade_client_id` / `snaptrade_consumer_key` properties and SHALL import the unchanged payload via `ImportService.import_trades()` with `BrokerType.SNAPTRADE`, exactly like the IBKR and Schwab syncs. The SnapTrade client SHALL NOT parse, aggregate, deduplicate or persist trade data. The sync result SHALL use the existing `BrokerSyncResult` shape, including protection outcomes.

#### Scenario: Syncing a SnapTrade account
- **WHEN** the user initiates an API sync for a linked `SNAPTRADE` account with configured credentials
- **THEN** the system SHALL check the linked brokerage authorization, fetch all transaction pages and import them via `ImportService.import_trades()` with `BrokerType.SNAPTRADE`
- **THEN** the sync SHALL create raw transactions and logical executions and link executions to their trades

#### Scenario: SnapTrade sync respects protected trades
- **GIVEN** a metadata-protected trade in the target SnapTrade account
- **WHEN** a SnapTrade sync runs
- **THEN** the protected trade SHALL be isolated from the projection rebuild exactly as during an IBKR or Schwab sync, and the outcome SHALL be reported in the sync result

#### Scenario: Syncing a SnapTrade account without credentials
- **WHEN** the `SNAPTRADE` account has no stored `snaptrade_client_id` or `snaptrade_consumer_key` property
- **THEN** the system SHALL return HTTP 400 indicating missing configuration

### Requirement: One import per account at a time
The system SHALL NOT write two imports for the same account at the same time, regardless of trigger or backend worker. A later import SHALL wait for the running one.

#### Scenario: Manual and scheduled sync together
- **WHEN** both start for the same account at the same time
- **THEN** they SHALL import one after the other and create no duplicates

### Requirement: IBKR sync requests the needed number of days
The IBKR sync SHALL request the report as a number of past days, at most 365, and SHALL NOT send a date as the period.

#### Scenario: Seven-day lookback
- **WHEN** a sync for the last 7 days runs
- **THEN** the Flex request SHALL ask for 7 days

### Requirement: IBKR polling waits for a report in progress
The IBKR sync SHALL keep polling while IBKR reports code 1019 and SHALL stay within 10 requests per minute.

#### Scenario: Report in progress
- **WHEN** the first poll returns 1019 and the second returns the report
- **THEN** the sync SHALL import the report

### Requirement: Sync errors contain no credentials
Errors, logs, stored runs and API responses of a sync SHALL NOT contain tokens, keys or URLs with credentials.

#### Scenario: HTTP error from IBKR
- **WHEN** IBKR answers with HTTP 403
- **THEN** the error SHALL name the status code and SHALL NOT contain the Flex token

