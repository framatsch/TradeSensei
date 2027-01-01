## MODIFIED Requirements

### Requirement: Metadata-protected trades are isolated from the projection rebuild

During a raw-pipeline projection rebuild, the system SHALL treat every **closed** trade
with `is_manually_edited=true` as immutable. Specifically, for a closed protected trade
the system SHALL exclude that trade's non-deleted `LogicalExecution` rows from the
aggregation input (both combo grouping and FIFO matching), SHALL NOT apply any field
update to the trade, and SHALL NOT reassign any of the trade's executions to another
trade during trade-link backfill.

An **open** trade with `is_manually_edited=true` (`closed_at IS NULL`) SHALL instead
participate in the rebuild as a seed lot: its non-deleted `LogicalExecution` rows SHALL
enter the FIFO aggregation input carrying the trade's identifier, so that an incoming
closing execution can be matched against it. The system SHALL NOT create a second trade
row from a seed lot that is unmatched or fully closed, SHALL NOT mutate the values of the
seeded executions, and SHALL NOT reassign a seeded execution to a different trade. When an
incoming closing execution covers only a part of the seed lot, the protected trade SHALL
become the closed part, the rest SHALL become a separate open trade, and the seeded
execution SHALL be split between both. When a seed lot remains unmatched at
the end of aggregation, the trade SHALL remain open and unchanged.

The rule for a partly covered seed lot applies to single-instrument trades. An open
protected spread SHALL stay one trade: closing executions of any of its contracts SHALL be
linked to it, and it SHALL stay open until all its contracts are flat.

Every non-deleted closing execution that an open protected spread already holds SHALL stay
with it and SHALL reduce the open quantity of its contract before any other closing
execution is matched. This SHALL apply whatever the origin of the execution, and also when it
has no broker order id or no opening/closing marker, as long as its contract is known from the
contract id or from expiry, type and strike.

Protected trades remain exempt from deletion as already specified.

For Schwab imports, a zero-insert pass (no newly inserted raw rows, no released raw
rows, no overwrite override) SHALL still run a projection rebuild when at least one
open metadata-protected trade has a non-deleted, unlinked execution on the same
contract that can be absorbed by FIFO matching. Contracts with an unresolved manual
stand-in (`origin='manual'` and `source_id IS NULL`) SHALL be excluded from this
trigger.

#### Scenario: Protected closed trade survives a re-import unchanged

- **GIVEN** a closed, metadata-protected trade `T` with linked opening and closing executions
- **WHEN** a raw-pipeline import runs for `T`'s account
- **THEN** `T.closed_at`, `T.pnl`, and `T.net_pnl` SHALL be unchanged
- **THEN** every execution linked to `T` SHALL still have `trade_id = T.id`
- **THEN** no new trade SHALL be created from `T`'s executions

#### Scenario: Closed protected trade executions do not enter FIFO aggregation

- **GIVEN** a closed metadata-protected trade `T` with two non-deleted executions
- **WHEN** the rebuild collects executions for aggregation
- **THEN** neither execution SHALL appear in the FIFO or combo aggregation input

#### Scenario: Open protected trade enters FIFO as a seed lot

- **GIVEN** an open metadata-protected trade `T` for instrument `I` with one non-deleted opening execution `E1`
- **WHEN** the rebuild collects executions for aggregation
- **THEN** `E1` SHALL appear in the FIFO aggregation input carrying `T`'s identifier
- **THEN** no additional trade row SHALL be created for `E1`

#### Scenario: Unmatched seed lot leaves the trade untouched

- **GIVEN** an open metadata-protected trade `T` seeded into aggregation
- **WHEN** the import contains no closing execution for `T`'s contract
- **THEN** `T.closed_at` SHALL remain `NULL`
- **THEN** `T`'s quantity, entry price, and commission SHALL be unchanged
- **THEN** `E1.trade_id` SHALL still be `T.id`

#### Scenario: Zero-insert Schwab import still heals a previously stuck protected close

- **GIVEN** a Schwab account with an open metadata-protected trade `T` and an unlinked closing execution `E2` on the same `(symbol, conid)`
- **AND** the import payload contributes no newly inserted or released raw rows
- **WHEN** the import runs with `overwrite_manually_edited=false`
- **THEN** the projection rebuild SHALL still run
- **THEN** `E2` SHALL be linked to `T`
- **THEN** `T` SHALL close using broker-derived aggregate fields

#### Scenario: Unresolved manual stand-in does not trigger zero-insert rebuild

- **GIVEN** a contract `C` with an unresolved manual stand-in (`origin='manual'`, `source_id IS NULL`)
- **AND** an unlinked imported execution exists for `C`
- **WHEN** a zero-insert Schwab import runs without overwrite
- **THEN** this condition alone SHALL NOT trigger a projection rebuild

#### Scenario: Backfill refuses to steal a protected trade's execution

- **GIVEN** an execution `E` linked to a metadata-protected trade `T`
- **WHEN** trade-link backfill computes an assignment that would move `E` to a different trade
- **THEN** the assignment SHALL be discarded and `E.trade_id` SHALL remain `T.id`

#### Scenario: Partial close of an open protected trade keeps the rest open

- **GIVEN** an open metadata-protected trade `T` with one opening execution of 100
- **WHEN** an import brings a closing execution of 50
- **THEN** `T` SHALL be closed with quantity 50, one opening leg of 50 and one closing leg of 50, and SHALL keep its documentation
- **THEN** a second trade SHALL be open with quantity 50 and one opening leg of 50
- **THEN** the import SHALL NOT skip the open rest as a protected position
- **WHEN** a later import brings a closing execution for the other 50
- **THEN** the second trade SHALL be closed with complete legs

#### Scenario: Documented spread closed leg by leg

- **GIVEN** an open metadata-protected spread with one contract per leg
- **WHEN** one import brings the close of the short leg and two later imports bring unrelated executions
- **THEN** the spread SHALL stay one open trade under its id, with the same closing execution after each import
- **WHEN** a further import brings the close of the long leg
- **THEN** the spread SHALL be closed under the same id and SHALL keep its documentation

#### Scenario: Manual closing leg and the late broker row

- **GIVEN** an open metadata-protected spread that holds a manual closing leg for the short put with its contract id
- **WHEN** an import brings the broker's own close of the short put
- **THEN** the manual leg SHALL stay linked and the broker row SHALL NOT be linked to the spread as well
- **THEN** the broker row SHALL follow the existing rules for closes without an opening
