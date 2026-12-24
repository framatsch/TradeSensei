## MODIFIED Requirements

### Requirement: Split-child cleanup preserves user-modified rows
The repository operation that purges split children before re-aggregation (`delete_split_children_for_account`) SHALL exclude any row with `user_modified = True`. The operation that restores soft-deleted imported parents (`restore_split_parents_for_account`) SHALL NOT restore a parent whose surviving split children include a `user_modified = True` row.

A split family is an execution that was split, together with all rows that descend from it through `parent_id`, across any number of split levels. When a non-deleted row of a family is linked to a trade with `is_manually_edited = True`, open or closed, the cleanup SHALL treat the family as protected:

- Every non-deleted row linked to such a trade SHALL be kept with its `trade_id`, quantity, price and commission unchanged.
- Rows with `user_modified = True` SHALL be kept as before.
- All other split rows of the family SHALL be replaced by one remainder row that holds the quantity and commission of the root execution not covered by the kept rows. No remainder row SHALL be created when nothing is left.
- The root execution SHALL stay soft-deleted.

The non-deleted rows of a protected family SHALL sum to the root quantity after every import. Repeating an import SHALL NOT split the remainder into more rows than the trades that use it require.

#### Scenario: User-modified split child survives re-import
- **GIVEN** a broker file whose re-import triggers `delete_split_children_for_account`
- **GIVEN** an existing split child `E1a` with `origin='split'` and `user_modified=true`
- **WHEN** the import runs the split-children purge
- **THEN** `E1a` SHALL remain in the database
- **THEN** all other split children with `user_modified=false` that are not held by a trade with `is_manually_edited=true` SHALL be hard-deleted

#### Scenario: Protected parent is not restored
- **GIVEN** an original imported execution `E1` (soft-deleted, `deleted=true`) with a surviving user-modified child `E1a`
- **WHEN** the import runs `restore_split_parents_for_account`
- **THEN** `E1` SHALL remain `deleted=true`
- **THEN** `E1a` SHALL keep its `trade_id`

#### Scenario: Unprotected parent is restored normally
- **GIVEN** an original imported execution `E2` (soft-deleted) whose split children have all been purged (none `user_modified`)
- **WHEN** the import runs `restore_split_parents_for_account`
- **THEN** `E2` SHALL be updated to `deleted=false, trade_id=NULL`

#### Scenario: Shared closing execution with documented trades
- **GIVEN** two purchases of 50 and one sale of 100 that closed trades `T1` and `T2`
- **GIVEN** one or both trades are documented
- **WHEN** later imports bring new executions in other instruments
- **THEN** each trade SHALL still have one opening leg of 50 and one closing leg of 50
- **THEN** status, quantity, P&L and net P&L of both trades SHALL be unchanged and no execution SHALL be left without a trade

#### Scenario: Shared opening execution with documented trades
- **GIVEN** one purchase of 100 and two sales of 50 that closed trades `T1` and `T2`
- **GIVEN** the first, the second or both trades are documented
- **WHEN** later imports bring new executions in other instruments
- **THEN** both trades SHALL still exist, each with one opening leg of 50 and one closing leg of 50
- **THEN** P&L and net P&L of both trades SHALL be unchanged

#### Scenario: Only the open part is documented
- **GIVEN** one purchase of 100 and one sale of 50, so that `T1` is closed with 50 and `T2` is open with 50
- **GIVEN** `T2` is documented and `T1` is not
- **WHEN** a later import brings a new execution in another instrument
- **THEN** `T1` SHALL stay closed with 50 and `T2` SHALL stay open with one opening leg of 50
- **WHEN** a further import brings the sale of the last 50
- **THEN** `T2` SHALL be closed with one opening leg of 50 and one closing leg of 50

#### Scenario: Execution split over several levels
- **GIVEN** one purchase of 100 and a sale of 50 that closed the documented trade `T1`
- **WHEN** two later imports each bring a sale of 25
- **THEN** `T1` SHALL be unchanged and two further closed trades of 25 SHALL exist with complete legs

#### Scenario: Remainder does not fragment
- **GIVEN** three identical spreads closed by one order, of which one is documented
- **WHEN** four further imports bring new executions in other instruments
- **THEN** each spread SHALL still have exactly two opening and two closing legs of one contract
- **THEN** the number of non-deleted executions of these contracts SHALL be the same after each import

#### Scenario: No documented trade in the family
- **GIVEN** two trades that share one split execution and neither is documented
- **WHEN** a later import triggers a rebuild
- **THEN** the split children SHALL be purged, the parent restored and the split recreated as before

### Requirement: Overwrite user modifications override
When the caller sets `overwrite_manually_edited=True` on an import request (form field on `POST /api/v1/imports/upload`, body field on `POST /api/v1/imports/flex`), the protection gates defined by "Split-child cleanup preserves user-modified rows" and "Trade rebuild preserves user-modified executions" SHALL be bypassed for that import: user-modified split children SHALL be hard-deleted and their parents restored, and user-modified trade legs SHALL be subject to normal rebuild. The frontend import dialog SHALL label the corresponding checkbox "Overwrite user modifications".

The override SHALL NOT remove rows linked to a trade with `is_manually_edited = True`, whether or not these rows are `user_modified`. Such a trade stays isolated during an overwrite import, so its share could not be recreated. `user_modified` rows of a protected split family that are not linked to such a trade SHALL be replaced by the remainder row.

#### Scenario: Override wipes user-modified split children
- **GIVEN** a user-modified split child `E1a` whose split family has no row on a documented trade
- **WHEN** an import runs with `overwrite_manually_edited=true`
- **THEN** `E1a` SHALL be hard-deleted
- **THEN** its parent `E1` SHALL be restored (`deleted=false`)
- **THEN** re-aggregation SHALL produce the pristine broker projection

#### Scenario: Default import protects user modifications
- **WHEN** an import runs with `overwrite_manually_edited=false` (default)
- **THEN** the protection gates SHALL apply

#### Scenario: UI checkbox label
- **WHEN** a user opens the import dialog
- **THEN** the override control SHALL be labelled "Overwrite user modifications"
- **THEN** the control's help text SHALL explain that manually edited executions and trades will be replaced by broker data

#### Scenario: Override keeps the share of a documented trade
- **GIVEN** two closed trades that share one split execution and at least one of them is documented
- **WHEN** an import runs with `overwrite_manually_edited=true`
- **THEN** both trades SHALL keep their share, P&L and net P&L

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

## ADDED Requirements

### Requirement: Remainder rows behave like the matching part of the original execution
A remainder row of a protected split family SHALL carry the root's realised P&L in proportion to its quantity. In the aggregation input, every row of the family SHALL carry the broker order identifier of the root execution and the root's net cash in proportion to its quantity. Rows linked to a protected trade SHALL keep their stored values.

For a root execution that closes one position and opens the opposite one (`is_mixed_execution = True`), the remainder SHALL carry a P&L only while it still contains a part that closes a position, so that the opening part is never treated as a closing execution.

Remainder rows and rows of protected families SHALL be ordered by the root's execution time and source identifier. Within one family the remainder SHALL be consumed before a row linked to an open protected trade.

#### Scenario: Spreads closed with one order
- **GIVEN** two or three identical two-leg spreads that were closed by one order
- **GIVEN** one of the spreads is documented
- **WHEN** a later import brings a new execution in another instrument
- **THEN** all spreads SHALL remain closed with unchanged P&L and no single-leg trade SHALL be created

#### Scenario: Position flip
- **GIVEN** a purchase of 50 and one sale of 100 that closed the long trade `T1` and opened the short trade `T2` with 50
- **GIVEN** exactly one of the two trades is documented
- **WHEN** a later import brings a new execution in another instrument
- **THEN** `T1` SHALL stay closed with unchanged P&L and `T2` SHALL stay open with quantity 50
- **THEN** no execution SHALL be left without a trade

#### Scenario: Flip that closes two trades
- **GIVEN** two purchases of 50 and one sale of 150 that closed the long trades `T1` and `T2` and opened the short trade `T3` with 50
- **GIVEN** exactly one of the three trades is documented
- **WHEN** a later import brings a new execution in another instrument
- **THEN** status, quantity, P&L and net P&L of all three trades SHALL be unchanged

#### Scenario: Purchase and sales in the same second
- **GIVEN** a purchase of 100 and two sales of 50 with the same execution time that closed `T1` and `T2`
- **GIVEN** one of the two trades is documented
- **WHEN** a later import brings a new execution in another instrument
- **THEN** both trades SHALL stay closed with unchanged P&L

### Requirement: Holders of a protected split share are not a fallback match target
A trade with `is_manually_edited = True` that holds a non-deleted row of a protected split family SHALL NOT be selected for a rebuilt position through the contract and opening time key, and SHALL NOT cause a rebuilt position with the same key to be skipped. An open protected trade SHALL still be found through its own execution. The skip check SHALL stay in effect when another protected trade of the account without executions has the same key.

#### Scenario: Sibling with the same opening time is kept
- **GIVEN** one purchase of 100 and a sale of 50 that closed the documented trade `T1`
- **WHEN** a later import brings a second sale of 50
- **THEN** a second closed trade with one opening leg of 50 and one closing leg of 50 SHALL exist
- **THEN** no leg of the second trade SHALL be linked to `T1`

#### Scenario: Documented trade without executions keeps its skip protection
- **GIVEN** a documented trade that owns no non-deleted execution
- **WHEN** a rebuilt position has the same contract and opening time
- **THEN** the existing skip behaviour SHALL apply

### Requirement: Trades split from an open documented trade inherit its documentation
When an import creates a new trade from an execution that is linked to an open trade with `is_manually_edited = True`, the system SHALL copy `journal`, `playbook_id`, `user_rating` and the taxonomy assignments of the documented trade to the new trade. When at least one of these is copied, the new trade SHALL be marked `is_manually_edited = True`. The documentation of the existing trade SHALL be unchanged.

The copy SHALL happen only when the new trade is created. Later imports SHALL NOT overwrite the documentation of either trade.

#### Scenario: Open rest inherits on a partial sale
- **GIVEN** an open trade `T` over 100 with a journal, a playbook, a rating and a tag
- **WHEN** an import brings a sale of 50
- **THEN** `T` SHALL be closed with 50 and keep its documentation
- **THEN** the open rest of 50 SHALL have the same journal, playbook, rating and tag and SHALL be marked as documented

#### Scenario: Several partial sales in one import
- **GIVEN** an open documented trade over 100
- **WHEN** one import brings sales of 30 and 20
- **THEN** both closed trades and the open rest of 50 SHALL carry the documentation

#### Scenario: Later changes stay separate
- **GIVEN** an open rest that inherited its documentation
- **WHEN** the user changes the journal of the rest and a later import runs
- **THEN** the rest SHALL keep the changed journal and the closed trade SHALL keep the original one
