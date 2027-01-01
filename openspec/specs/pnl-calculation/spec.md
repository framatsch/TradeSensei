# pnl-calculation Specification

## Purpose
TBD - created by archiving change unified-pnl-computation. Update Purpose after archive.
## Requirements
### Requirement: Dynamic Gross PnL Calculation
The system SHALL calculate the Gross PnL for a closed position dynamically from execution
prices, matched quantity, and contract multiplier, rather than from broker-provided
aggregated PnL fields.

#### Scenario: Long Position Closed
- **WHEN** a closing execution matches an open long lot
- **THEN** the matched Gross PnL SHALL be calculated as `(Exit Price - Entry Price) * Match Quantity * Multiplier`

#### Scenario: Short Position Closed
- **WHEN** a closing execution matches an open short lot
- **THEN** the matched Gross PnL SHALL be calculated as `(Entry Price - Exit Price) * Match Quantity * Multiplier`

### Requirement: Dynamic Net PnL Calculation
The system SHALL calculate the Net PnL of a position by subtracting the matched commissions
from the dynamically calculated Gross PnL.

#### Scenario: Net PnL Deducts Commissions
- **WHEN** a closing execution matches an open lot
- **THEN** the matched Net PnL SHALL be calculated as `Gross PnL - (Matched Lot Commission + Matched Execution Commission)`

#### Scenario: Commission Is Never Deducted Twice
- **WHEN** a `Trade` PnL is derived from its executions by any code path
- **THEN** the stored `pnl` SHALL be a gross value
- **AND** the stored `net_pnl` SHALL be that gross value minus the trade's total commission exactly once

### Requirement: Broker-Reported PnL Is Never Used As A Value
No code path that derives an aggregated `Trade`'s `pnl` or `net_pnl` SHALL read the numeric
value of `LogicalExecution.pnl`. Broker-reported PnL is retained as provenance metadata only.
This includes combo trades.

The only exception is a manual leg of a combo trade that cannot be assigned to a contract. It
contributes the P&L value the user stored on it.

#### Scenario: Batched Execution Match
- **WHEN** an execution matches multiple open lots with varying entry prices
- **THEN** the system SHALL NOT split or distribute the broker's reported PnL
- **AND** the system SHALL calculate Gross and Net PnL per match from execution prices and multipliers

#### Scenario: Broker Reports PnL Net Of Commission
- **WHEN** a broker's reported per-leg PnL is net of commission, as Interactive Brokers' `fifoPnlRealized` is
- **THEN** the system SHALL ignore that value entirely when computing `Trade.pnl`
- **AND** the resulting `Trade.pnl` SHALL be gross, independent of what the broker reported

#### Scenario: Broker Reports No PnL At All
- **WHEN** a broker does not report realised PnL, as Charles Schwab does not
- **THEN** the absence of a value SHALL NOT cause the trade's PnL to become zero, null, or otherwise degraded
- **AND** the trade's PnL SHALL be derived from execution prices exactly as for any other broker

#### Scenario: Split Execution Carrying Unprorated Broker PnL
- **WHEN** an execution that carries a broker-reported PnL is split into children
- **AND** a child retains the parent's full unprorated PnL value
- **THEN** the aggregated `Trade` PnL SHALL be unaffected by that retained value

#### Scenario: Combo trade with broker-reported P&L
- **WHEN** a combo trade is closed and its legs carry a P&L that is already net of commission
- **THEN** `Trade.pnl` SHALL be the gross value from the leg prices and `net_pnl` SHALL subtract the commission once

### Requirement: Broker PnL Presence As A Closing-Leg Signal Is Aggregator-Internal
Components other than the FIFO aggregator SHALL NOT infer opening/closing semantics, or the
availability of a broker-reported value, from the presence or absence of
`LogicalExecution.pnl`. The FIFO aggregator MAY use that presence to distinguish a closing
leg from an opening leg.

#### Scenario: Parser Emits A Presence-Only Sentinel
- **WHEN** a broker parser sets `pnl` to a fixed sentinel such as `Decimal("0")` purely to mark a closing leg
- **THEN** the FIFO aggregator SHALL treat it as a closing-leg marker
- **AND** every other consumer SHALL treat it as carrying no numeric meaning

#### Scenario: Re-Aggregation Encounters A Sentinel
- **WHEN** a trade is re-aggregated and one of its executions carries a sentinel `pnl`
- **THEN** the sentinel SHALL NOT be interpreted as a broker-reported PnL of zero
- **AND** the trade's PnL SHALL be derived from execution prices

### Requirement: Positions Without A Derivable Entry Price
The system SHALL handle a position that has no entry-side execution explicitly, rather than
by falling back to broker-reported PnL. Such a position has no price-derivable Gross PnL.

#### Scenario: Orphaned Closing Leg
- **WHEN** a trade's opening execution lies outside the imported period and the entry price is a placeholder
- **THEN** the system SHALL NOT compute a price-derived PnL from the placeholder
- **AND** the system SHALL mark the PnL as not derivable rather than emitting a misleading number

### Requirement: Commission credits reduce the cost of a trade
The IBKR import SHALL store a commission with its sign: a charge as a positive value and a credit, which the
broker reports as a positive `ibCommission`, as a negative value. A credit SHALL raise `net_pnl`.
When a row reports both `ibCommission` and `commission`, the one with the larger absolute value
SHALL be used with its sign. An execution with a credit SHALL be linked and divided like any other.

#### Scenario: Partial fill with a credit
- **GIVEN** a spread with a gross result of 26.00, charges of 4.1725816 and a credit of 0.2107716 on two closing fills
- **WHEN** the import closes the trade
- **THEN** its `commission` SHALL be 3.96181 and its `net_pnl` 22.03819, the sum the broker reports

#### Scenario: Execution with a credit is divided between two trades
- **WHEN** a closing execution of two contracts with commission -0.10 closes two trades of one contract each
- **THEN** each trade SHALL be linked to a share with commission -0.05 and the import SHALL NOT fail

### Requirement: Stored combo results are corrected once
A data migration SHALL set the sign of stored IBKR commission credits on the broker row, on the
imported execution and on all shares derived from it, including deleted rows, unless the user has changed
the execution. It SHALL then recalculate `commission`, `pnl` and `net_pnl` of every closed combo
trade from its active legs, and `commission` and `net_pnl` of every other trade that holds a
corrected execution. This SHALL include documented trades. It SHALL leave `closed_at`, the links
and all documentation unchanged.

A combo trade SHALL be skipped and logged when its contracts are not flat, a leg has no contract, or a
corporate action of its symbol lies in its holding period. Running the migration again SHALL change nothing.

#### Scenario: Documented closed spread
- **GIVEN** a closed, documented TLT 80/75 spread with stored `pnl` -56.00 and `net_pnl` -60.00, gross result -52.00 and commission 4.00
- **WHEN** the migration runs
- **THEN** the trade SHALL have `pnl` -52.00 and `net_pnl` -56.00, and the same journal, tags, notes, playbook and `closed_at`

#### Scenario: Documented single trade with a credit
- **GIVEN** a closed documented call bought at 1.00 with commission 1.00 and sold at 1.50 with a credit of 0.21, stored with `commission` 1.21 and `net_pnl` 48.79
- **WHEN** the migration runs
- **THEN** the trade SHALL have `commission` 0.79 and `net_pnl` 49.21

#### Scenario: Leg without a contract
- **GIVEN** a closed combo trade with a manual leg that has neither contract id nor option terms
- **WHEN** the migration runs
- **THEN** the trade SHALL be unchanged

