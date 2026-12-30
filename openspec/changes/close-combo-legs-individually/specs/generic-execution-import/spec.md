## MODIFIED Requirements

### Requirement: Mapping to canonical raw executions
The adapter SHALL map each execution to a canonical raw execution: `side` `BUY`→`LONG`, `SELL`→`SHORT`; `position_effect` `OPEN`→`open_close='O'`, `CLOSE`→`'C'`, `CLOSE_OPEN`→ same representation as an IBKR mixed execution with `is_mixed_execution=true`, absent→`None`; `option.*`→`strike`/`expiry`/`option_type`; `realized_pnl`→`pnl`; `order_id`→`order_id`. `conid` SHALL be `contract_id` when provided, otherwise for options a deterministic key `"{symbol}:{expiry:%Y%m%d}:{right}:{strike normalized}"`, otherwise `NULL`. When `order_id` is present, `net_cash` SHALL be derived with the same sign convention as IBKR `netCash`. The original row SHALL be stored in `raw_data`.

#### Scenario: Two option contracts on the same underlying stay separate
- **WHEN** a file contains SPY 580C and SPY 590C executions without `contract_id`
- **THEN** they SHALL receive different `conid` values and SHALL NOT be FIFO-matched against each other

#### Scenario: Position flip
- **WHEN** an execution has `position_effect: "CLOSE_OPEN"`
- **THEN** the resulting logical execution SHALL have `is_mixed_execution=true` and aggregate exactly like an IBKR `C;O` execution

#### Scenario: Equivalence with native IBKR import
- **WHEN** each IBKR test fixture is converted to the generic format (preserving `transactionID`→`external_id`, `brokerageOrderID`→`order_id`, `conid`→`contract_id`, open/close indicator, splits) and imported into a fresh `GENERIC` account
- **THEN** the resulting trades (symbols, directions, quantities, prices, commissions, P&L, open/closed state, combo grouping) SHALL equal those of the native IBKR import of the same fixture, as long as the fixture contains no commission credit, which the generic format cannot express
