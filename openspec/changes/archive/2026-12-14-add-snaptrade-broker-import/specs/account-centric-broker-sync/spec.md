## ADDED Requirements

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
