# snaptrade-transaction-import Specification

## Purpose
Define expected behavior for SnapTrade remote sync (pagination, rate limits, authorization checks, `/orders/v2` timestamp enrichment), canonical transaction mapping (equities, options, lifecycle events, non-trade filtering, idempotency, sub-account binding), and the Import page SnapTrade sync UI.

## Requirements

### Requirement: SnapTrade is a registered broker adapter
The system SHALL register exactly one broker adapter with key `snaptrade`, serving `AccountType.SNAPTRADE`, with the `file_import` (`json`), `account_binding`, `remote_sync` and `connection` capabilities. Its import policy SHALL use `account_scoped_identity=True` and `self_heal_pending_protected_close=False`. `ImportService.import_trades()`, `aggregator.py`, and `BrokerService.sync_account()` SHALL contain no SnapTrade-specific changes or branching.

#### Scenario: Adapter resolution
- **WHEN** a sync or import is requested for an account of type `SNAPTRADE`
- **THEN** the registry SHALL resolve the `snaptrade` adapter

#### Scenario: Broker-agnostic guard covers SnapTrade
- **WHEN** the broker-agnostic guard test inspects the import service source
- **THEN** it SHALL also assert the absence of `BrokerType.SNAPTRADE` and `AccountType.SNAPTRADE`

### Requirement: Remote sync fetches SnapTrade transactions unchanged
The SnapTrade `remote_sync` capability SHALL fetch the linked sub-account's transactions from SnapTrade's account transactions endpoint, using the account's decrypted credential properties. It SHALL ignore `SyncWindow.days`: when `from_date` is supplied it SHALL pass it as `startDate`, and when `from_date` is omitted (`None`) it SHALL always omit `startDate` (full available history), even when `settings.snaptrade_last_sync_at` is set. It SHALL fetch every page and, when any transaction carries a recent untimed date within the 90-day orders lookback window, SHALL fetch `GET /accounts/{accountId}/orders/v2?days=90` on a best-effort basis (non-fatal on non-auth errors) and return the raw transaction (and optional `orders`) objects unchanged in a JSON envelope that carries the `snaptrade_account_id`. It SHALL NOT parse, aggregate, deduplicate or persist trades. On success it SHALL set `settings.snaptrade_last_sync_at` (merged into the existing settings) in the same transaction as the import.

#### Scenario: Paginated history
- **WHEN** SnapTrade reports `total` greater than the page limit of 1000
- **THEN** the system SHALL request further pages by increasing `offset` by `limit` until `offset >= total` and SHALL include all transactions in the payload

#### Scenario: Start date honored and omitted full-history fallback
- **WHEN** the sync is requested with `from_date`
- **THEN** the request SHALL pass it as `startDate`
- **WHEN** the sync is requested without `from_date` (whether on first sync or with a prior `settings.snaptrade_last_sync_at`)
- **THEN** the request SHALL omit `startDate` and fetch the full available history

#### Scenario: Unlinked account
- **WHEN** a sync is requested for a `SNAPTRADE` account without `snaptrade_account_id`
- **THEN** the system SHALL return HTTP 400 stating that the account is not linked to a SnapTrade sub-account

#### Scenario: Failed import does not advance last sync
- **WHEN** the import after a successful fetch raises an error
- **THEN** `settings.snaptrade_last_sync_at` SHALL keep its previous value

### Requirement: SnapTrade rate limits are respected
The SnapTrade client SHALL throttle requests to at most 10 per rolling 60 seconds per `(client_id, snaptrade_account_id)`. On HTTP 429 it SHALL wait for the reset interval reported by SnapTrade's rate-limit headers, or back off exponentially when no header is present, retrying at most 3 times. When retries are exhausted or SnapTrade is unavailable, the sync SHALL fail with HTTP 503.

#### Scenario: Throttled request is retried
- **WHEN** SnapTrade answers 429 with `X-RateLimit-Account-Reset: 7` and the retry succeeds
- **THEN** the client SHALL wait about 7 seconds before retrying and the sync SHALL succeed

#### Scenario: Persistent throttling
- **WHEN** SnapTrade answers 429 on every retry
- **THEN** the sync SHALL fail with HTTP 503 and no data SHALL be written

### Requirement: Expired brokerage authorization is reported with a structured code
Before fetching transactions, the system SHALL check the linked brokerage authorization via `GET /authorizations/{snaptrade_authorization_id}`. If SnapTrade reports the authorization as disabled, or answers a request with a disabled or expired connection error (`402` codes `3003`/`3019`), the sync SHALL fail with HTTP 409. The detail SHALL be `{"code": "SNAPTRADE_AUTHORIZATION_EXPIRED", "message": …, "authorization_id": …}`, and no data SHALL be imported. If SnapTrade returns HTTP 404 because the authorization was deleted in SnapTrade, the sync SHALL fail with HTTP 400 instructing the user to connect or re-link the account in Account Settings.

#### Scenario: Disabled connection
- **WHEN** a sync runs for an account whose SnapTrade authorization has `disabled: true`
- **THEN** the response SHALL be HTTP 409 with code `SNAPTRADE_AUTHORIZATION_EXPIRED` and the account's `authorization_id`
- **THEN** no raw transactions SHALL be created

#### Scenario: Deleted connection
- **WHEN** a sync runs for an account whose `GET /authorizations/{id}` returns HTTP 404
- **THEN** the response SHALL be HTTP 400 instructing the user to connect or re-link in Account Settings
- **THEN** no raw transactions SHALL be created

#### Scenario: Reconnect call to action in the Import page
- **WHEN** the Import page receives `SNAPTRADE_AUTHORIZATION_EXPIRED`
- **THEN** it SHALL show a dashed warning callout with a "Reconnect brokerage" action that opens the reconnect portal URL in a new browser tab (`noopener,noreferrer`) and prompts the user to retry sync afterwards

### Requirement: SnapTrade trades map to canonical raw executions
The SnapTrade parser SHALL convert each trade transaction into one `BrokerRawTransactionCreate`:
- `quantity = |units|`, `price = |price|`, `commission = |fee|`, `net_cash = amount`;
- `executed_at` from `date` in UTC; untimed (`00:00:00Z` / date-only) trade rows SHALL be enriched 1:1 with `time_executed` from matching executed `orders` in the envelope (matched by normalized symbol, direction, quantity, UTC or `America/New_York` date, and tiered price tolerance), falling back to `+1 second` for untimed closing legs (`open_close = 'C'`) when no matching order exists;
- `currency` from `priced_in`;
- `raw_data` set to the original object.

Types map as follows:

| Type | Direction | `open_close` | `pnl` |
|---|---|---|---|
| `BUY` | LONG | `None` | `None` |
| `SELL` | SHORT | `C` | `0` |
| `SELL_SHORT` | SHORT | `O` | `None` |
| `BUY_TO_COVER` | LONG | `C` | `0` |
| `BUY_TO_OPEN` | LONG | `O` | `None` |
| `SELL_TO_OPEN` | SHORT | `O` | `None` |
| `BUY_TO_CLOSE` | LONG | `C` | `0` |
| `SELL_TO_CLOSE` | SHORT | `C` | `0` |

Stock-like instruments (`stock`, `etf`, `adr`, `cef`, `preferred_stock`, `mutualfund`) SHALL map to `EQUITY`. Option instruments SHALL map to `OPTION` with these fields:
- the OCC symbol as `symbol`;
- `strike` and `expiry` from the instrument;
- `option_type` `C`/`P`;
- `multiplier` from the instrument.

#### Scenario: Long stock round trip
- **WHEN** the payload contains a `BUY` of 10 AAPL at 150 and a later `SELL` of 10 AAPL at 160 (units `-10`)
- **THEN** the import SHALL produce one closed LONG trade of quantity 10 with computed `pnl` and `net_pnl`

#### Scenario: Short stock round trip
- **WHEN** the payload contains a `SELL_SHORT` of 10 AAPL at 160 and a later `BUY_TO_COVER` of 10 AAPL at 150
- **THEN** the import SHALL produce one closed SHORT trade of quantity 10 with computed `pnl` and `net_pnl`

#### Scenario: Short put opened and closed
- **WHEN** the payload contains `SELL_TO_OPEN` of 1 contract `AAPL  261218P00150000` at 2.50 and a later `BUY_TO_CLOSE` at 1.00
- **THEN** the import SHALL produce one closed SHORT option trade with strike 150, expiry 2026-12-18, option type `P` and multiplier 100

#### Scenario: Mini option multiplier
- **WHEN** an option instrument reports `multiplier` 10
- **THEN** the execution SHALL carry multiplier 10

#### Scenario: Unsupported instrument kind
- **WHEN** a trade transaction references a `future`, `crypto` or unknown instrument kind, has no instrument, or is priced in a non-fiat asset
- **THEN** the row SHALL be skipped and a warning naming the transaction and the reason SHALL be added to the import result

### Requirement: Option lifecycle events close the option position
`OPTIONEXPIRATION`, `OPTIONASSIGNMENT` and `OPTIONEXERCISE` transactions SHALL map to closing option executions:
- `price = 0`, `commission = |fee|` when `fee` is present else `0`, `open_close = 'C'`, `pnl = 0`, `quantity = |units|`;
- direction SHORT when `units < 0` (a long position is removed) and LONG when `units > 0` (a short position is removed);
- when `date` is date-only or exact midnight UTC (`00:00:00`), `executed_at` SHALL be normalized to `23:59:59Z` of that date so same-day/0DTE expirations, assignments, and exercises sort after intraday opens in FIFO (while the fallback fingerprint continues hashing the raw `date` string).

The parser SHALL NOT synthesize an underlying stock execution. An underlying stock transaction delivered separately by SnapTrade SHALL be imported as a normal trade.

#### Scenario: Long call expires worthless
- **WHEN** the payload contains `BUY_TO_OPEN` of 2 calls followed by `OPTIONEXPIRATION` with units `-2` for the same contract
- **THEN** the option trade SHALL be closed with an exit price of 0 and no open option position SHALL remain

#### Scenario: Same-day 0DTE expiration ordering
- **WHEN** the payload contains `BUY_TO_OPEN` at `2026-12-18T14:30:00Z` and `OPTIONEXPIRATION` with `date: "2026-12-18"` (or `"2026-12-18T00:00:00Z"`)
- **THEN** the expiration SHALL be normalized to `2026-12-18T23:59:59Z`, sorting after the opening fill and closing the trade cleanly without creating an orphan close

#### Scenario: Short put assigned with separate stock leg
- **WHEN** the payload contains `SELL_TO_OPEN` of 1 put, `OPTIONASSIGNMENT` with units `1` for that put, and a `BUY` of 100 shares of the underlying at the strike
- **THEN** the short put SHALL be closed at price 0 (preserving any reported `|fee|`) and a LONG stock position of 100 shares SHALL exist, with no duplicate stock leg

#### Scenario: Lifecycle event without units
- **WHEN** a lifecycle transaction has `units` 0 or missing
- **THEN** it SHALL be skipped with a warning

### Requirement: Non-trade SnapTrade transactions are excluded
The parser SHALL silently skip cash and income transactions without creating executions or warnings:
- `DIVIDEND`, `SUBSTITUTE_DIVIDEND`, `CAPITAL_GAINS_LONG`, `CAPITAL_GAINS_SHORT`
- `REI`, `STOCK_DIVIDEND`
- `CONTRIBUTION`, `WITHDRAWAL`, `INTEREST`, `FEE`, `TAX`
- `TRANSFER`, `EXTERNAL_ASSET_TRANSFER_IN`, `EXTERNAL_ASSET_TRANSFER_OUT`, `ADJUSTMENT`

For `SPLIT` it SHALL add one warning per symbol and date, asking the user to add the corporate action manually. For any other unknown type it SHALL add a warning naming the type.

#### Scenario: Dividend ignored
- **WHEN** the payload contains a `DIVIDEND` transaction
- **THEN** no execution SHALL be created and the import result SHALL contain no warning for it

#### Scenario: Split warning
- **WHEN** the payload contains a `SPLIT` transaction for NVDA on 2024-06-10
- **THEN** the import result SHALL contain a warning that mentions NVDA, 2024-06-10 and the manual corporate action

### Requirement: SnapTrade imports are idempotent per account
Each execution's native ID SHALL be `snaptrade:{transaction_id}`. When `transaction_id` is null, the native ID SHALL be a deterministic fingerprint of `date`, `type`, symbol, `units`, `price`, `amount` and `fee`, plus an ordinal for identical rows. Raw IDs SHALL be scoped to user and account, so overlapping sync windows create no duplicates and identical SnapTrade IDs in different accounts do not collide.

#### Scenario: Overlapping re-sync
- **WHEN** the same account is synced twice with overlapping windows
- **THEN** the second sync SHALL create no new raw transactions for already imported transactions and SHALL report them as skipped

#### Scenario: Missing transaction id
- **WHEN** a payload containing transactions with `transaction_id = null` is imported twice
- **THEN** the second import SHALL create no new raw transactions

#### Scenario: Two identical fills without id
- **WHEN** a payload contains two otherwise identical transactions with `transaction_id = null`
- **THEN** both SHALL be imported as distinct executions

### Requirement: Payload is bound to the linked sub-account
The SnapTrade account binding SHALL reject any payload, whether synced or uploaded as a file, whose `snaptrade_account_id` differs from the target account's linked sub-account, or whose target account is not linked.

#### Scenario: Upload of another sub-account's payload
- **WHEN** a SnapTrade JSON envelope for sub-account X is uploaded to an account linked to sub-account Y
- **THEN** the import SHALL fail with the account-mismatch error and no data SHALL be written

### Requirement: Import page supports SnapTrade sync
The Import page SHALL offer an API-sync flow for linked SnapTrade accounts and SHALL hide file upload for them. It SHALL render a simple optional clearable start-date input (without IBKR presets or "Save as default"). The start date SHALL be prefilled with `settings.snaptrade_last_sync_at` minus 3 days when present, and left empty (full history) otherwise; clearing the input SHALL trigger a full-history sync. The page SHALL display the result in the existing sync result panel.

#### Scenario: First sync of a linked account
- **WHEN** the user selects a linked SnapTrade account that was never synced
- **THEN** the start date SHALL be empty and a hint SHALL recommend a full-history first sync

#### Scenario: Subsequent sync and manual full-history clear
- **WHEN** the selected account has `settings.snaptrade_last_sync_at` 2026-12-10
- **THEN** the start date SHALL be prefilled with 2026-12-07
- **WHEN** the user clears the start date input and clicks sync
- **THEN** `from_date` SHALL be omitted and SnapTrade SHALL sync full available history

#### Scenario: Unlinked SnapTrade account
- **WHEN** the user selects a SnapTrade account without a link or without configured credentials
- **THEN** the page SHALL show a warning with a link to the account settings instead of the sync button
