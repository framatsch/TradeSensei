# combo-positions Specification

## Purpose
Manage execution grouping into multi-leg combination trades.
## Requirements
### Requirement: Execution legs carry typed option contract fields
The system SHALL store three typed, nullable fields on each execution leg —
`strike` (decimal), `expiry` (date), and `option_type` (`'C'` or `'P'`) — on both the
`logical_executions` and `broker_raw_transactions` tables. For option legs these SHALL be
derived from the OCC symbol during import; for non-option legs and manually created legs
they SHALL be `null`. `option_type` SHALL be constrained to `'C'`, `'P'`, or `null`. The
fields SHALL be included in the `LogicalExecutionRead` API response.

#### Scenario: Imported call option leg exposes strike, expiry, and type
- **WHEN** an IBKR or Schwab file with an option leg whose OCC symbol is `QQQ   251003C00712000` is imported
- **THEN** the persisted leg has `strike = 712.00`, `expiry = 2025-10-03`, and `option_type = "C"`
- **THEN** the leg's `symbol` remains the underlying `"QQQ"`

#### Scenario: Imported put option leg parses type P
- **WHEN** an option leg with OCC symbol `AAPL  260320P00150000` is imported
- **THEN** the persisted leg has `strike = 150.00`, `expiry = 2026-03-20`, and `option_type = "P"`

#### Scenario: Equity leg has null option fields
- **WHEN** an EQUITY leg (e.g. `AAPL`) is imported
- **THEN** the persisted leg has `strike = null`, `expiry = null`, and `option_type = null`

#### Scenario: API response includes the option fields
- **WHEN** a client fetches a trade whose legs include an option contract
- **THEN** each option leg in the response includes `strike`, `expiry`, and `option_type`; non-option legs include the same keys with `null` values

#### Scenario: Invalid option_type is rejected
- **WHEN** a leg record is created with `option_type = "X"`
- **THEN** validation fails with an error stating `option_type` must be `'C'`, `'P'`, or `None`

---

### Requirement: Existing imported option legs are backfilled with contract fields
The system SHALL backfill `strike`, `expiry`, and `option_type` for previously imported
option legs by re-deriving them from the full OCC symbol preserved in the raw transaction's
`raw_data`. Logical execution legs SHALL be backfilled by joining to their originating raw
transaction via `logical_executions.source_id = broker_raw_transactions.id`. Rows whose
`raw_data` symbol is not a valid OCC option string SHALL be left with `null` fields.

#### Scenario: Pre-existing option leg is backfilled after migration
- **WHEN** the migration runs against a database that already contains an imported option leg whose `raw_data` symbol is `QQQ   251003C00712000`
- **THEN** after upgrade the corresponding `logical_executions` and `broker_raw_transactions` rows have `strike = 712.00`, `expiry = 2025-10-03`, `option_type = "C"`

#### Scenario: Pre-existing equity leg is unchanged by backfill
- **WHEN** the migration runs and a leg's `raw_data` symbol is a plain equity ticker
- **THEN** its `strike`, `expiry`, and `option_type` remain `null`

### Requirement: Execution legs table shows Symbol and Asset Class for COMBO trades, and option contract details for any option leg
The system SHALL display, per execution leg row when the parent trade has `is_combo: true`,
a `Symbol` column and an `Asset Class` column; these two columns SHALL remain hidden for
standard (non-COMBO) trades since a non-COMBO trade has a single, already-known instrument.
Independently of `is_combo`, the system SHALL display `Strike`, `Type` (Call/Put), and
`Expiry` columns whenever the trade has at least one leg with a non-null `option_type` —
this applies equally to a standard single-option trade and to a COMBO trade with option
legs. Option contract columns SHALL render an em dash (`—`) for non-option legs and for
option legs whose contract fields are `null`. When the trade has no option legs at all,
the Strike/Type/Expiry columns SHALL be omitted entirely (not just dashed).

#### Scenario: COMBO trade shows per-leg symbol
- **WHEN** a user opens the trade detail page for a COMBO trade with one EQUITY leg (AAPL EQUITY) and one OPTION leg (AAPL OPTION)
- **THEN** the execution legs table has a Symbol column showing "AAPL" for both rows and an Asset Class column showing "EQUITY" and "OPTION" respectively

#### Scenario: COMBO trade shows per-leg option contract details
- **WHEN** a user opens the trade detail page for a COMBO vertical spread with a QQQ 712 Call leg and a QQQ 722 Call leg
- **THEN** the legs table shows Strike "712.00" / "722.00", Type "Call" / "Call", and the shared Expiry date for the two option rows

#### Scenario: Non-option leg shows dashes for contract columns
- **WHEN** a COMBO trade has an EQUITY leg alongside option legs
- **THEN** the EQUITY row shows "—" in the Strike, Type, and Expiry columns

#### Scenario: Standard trade hides symbol and asset-class columns
- **WHEN** a user opens a non-COMBO trade detail page
- **THEN** no Symbol or Asset Class column is present in the execution legs table

#### Scenario: Standard single-option trade shows Strike/Type/Expiry without Symbol/Asset Class
- **WHEN** a user opens a non-COMBO trade whose single leg has `option_type = "C"`, `strike = 712.00`, `expiry = 2025-10-03`
- **THEN** the execution legs table shows Strike "712.00", Type "Call", and Expiry "Oct 3, 2025" for that row
- **THEN** no Symbol or Asset Class column is present (unchanged, since the trade is not a COMBO)

#### Scenario: Standard equity trade shows no option columns
- **WHEN** a user opens a non-COMBO trade with no option legs
- **THEN** no Symbol, Asset Class, Strike, Type, or Expiry column is present in the execution legs table

---

### Requirement: ExecutionSummaryCard shows a per-instrument breakdown for COMBO trades and a contract label for single-option trades
The system SHALL replace the standard flat grid in `ExecutionSummaryCard` with a per-instrument summary when the trade has `is_combo: true`. Legs SHALL be grouped by `(symbol, asset_class, conid)` so that distinct option contracts (different strikes/expiries) within the same underlying remain visible as separate rows. For each group the card SHALL show: direction (LONG/SHORT), an instrument label, quantity with unit label ("shares" when multiplier=1, "contracts" when multiplier>1), the multiplier value when greater than 1 (displayed as `×50`, `×100`, etc. — taken from `leg.multiplier`, never hardcoded), per-unit price (VWAP of entry legs in the group), and notional value (`quantity × price × multiplier`). For option groups the instrument label SHALL be a **compact** contract label using only the leg's `option_type` and `strike` (e.g. `712 Call`) rather than the raw `conid` — the underlying symbol is omitted (already shown in the trade detail page header) and the expiry date is omitted (already a sortable column in the execution legs table below), to avoid repeating the same text on every row of a multi-leg strategy. Below the instrument rows, a totals row SHALL show the combined commission and the trade's `pnl` (if available), not the sum of the P&L values reported on the legs. When the trade has `combo_units`, a line above the instrument rows SHALL show the number of spreads, `Net entry` and `Net exit`, in the format of the trade list; without `combo_units` the line SHALL be omitted. The line SHALL wrap on narrow screens and SHALL NOT be part of the horizontally scrolling table. The standard flat grid (VWAP Entry, VWAP Exit, Total Quantity) SHALL be hidden for COMBO trades.

For standard (non-COMBO) trades with at least one option leg, the card SHALL retain the
flat grid layout but SHALL additionally display a human-readable contract label (e.g.
`QQQ 712 Call · Oct 3 2025`) as a subtitle or annotation, derived from the leg's
`option_type`, `strike`, and `expiry` fields. When those fields are `null` the label SHALL
be omitted. For standard equity trades (no option legs) the card SHALL remain unchanged.

#### Scenario: Vertical spread COMBO shows two contract rows
- **WHEN** a user opens the trade detail page for a COMBO trade containing a QQQ 712C leg and a QQQ 722C leg (different `conid`s)
- **THEN** the ExecutionSummaryCard shows one row labeled for the 712 Call contract and a separate row labeled for the 722 Call contract
- **THEN** a totals row shows combined commission and the trade's `pnl` (if available)

#### Scenario: Option instrument label uses compact contract details not conid
- **WHEN** a COMBO trade contains an option leg with `option_type = "C"`, `strike = 712.00`, `expiry = 2025-10-03`
- **THEN** that group's instrument label reads as a compact human-readable contract (e.g. "712 Call") and does not display the raw `conid`, the underlying symbol, or the expiry date as the primary label

#### Scenario: Covered call COMBO shows two instrument rows
- **WHEN** a user opens the trade detail page for a COMBO trade containing 100 AAPL EQUITY LONG legs and 2 AAPL OPTION SHORT legs (multiplier=100)
- **THEN** the ExecutionSummaryCard shows one row for `AAPL EQUITY — LONG — 100 shares — $150.00/share — Notional $15,000`
- **THEN** a second row shows the option contract (e.g. "150 Call") — SHORT — 2 contracts — $5.00/contract — Notional $1,000 (= 2 × $5.00 × 100)
- **THEN** a totals row shows combined commission and the trade's `pnl` (if available)

#### Scenario: COMBO card hides VWAP fields
- **WHEN** a user views the ExecutionSummaryCard for a COMBO trade
- **THEN** no `VWAP Entry`, `VWAP Exit`, or `Total Quantity` tiles are visible

#### Scenario: Standard single-option trade shows contract label on summary card
- **WHEN** a user views the ExecutionSummaryCard for a non-COMBO trade whose leg has `option_type = "C"`, `strike = 712.00`, `expiry = 2025-10-03`
- **THEN** the card renders the flat grid layout (VWAP Entry, VWAP Exit, Total Quantity, Commission) with a contract label subtitle (e.g. "QQQ 712 Call · Oct 3 2025")

#### Scenario: Standard equity trade card is unchanged
- **WHEN** a user views the ExecutionSummaryCard for a non-COMBO, non-option trade
- **THEN** the card renders the existing flat grid layout without any contract label

#### Scenario: Net prices on the detail page
- **WHEN** a user opens the detail page of a closed spread with `combo_units` 2, `net_entry_price` 1.615 and `net_exit_price` -0.50
- **THEN** the card shows 2 spreads, net entry `$1.615 Cr` and net exit `$0.50 Db` above the instrument rows

#### Scenario: Covered call has no net price line
- **WHEN** a user opens the detail page of a covered call
- **THEN** the card shows no line with net prices

### Requirement: Manual trade merge derives combo classification

When the user merges trades, the system SHALL set `is_combo=true` on the surviving trade when its resulting set of non-deleted executions spans two or more distinct `conid` values, and SHALL do so before re-aggregating the survivor so the combo aggregation branch is used. The merge validation SHALL permit differing `asset_class` across the merged trades when the result qualifies as a combo, and SHALL continue to require a matching `symbol` and `account_id`.

This closes the gap where a multi-leg position the importer did not recognise as a combo (for example legs opened in separate broker orders) could only be repaired by a manual merge, which previously produced a non-combo trade whose re-aggregation computed a volume-weighted average entry and exit price across different contracts — a meaningless value for a spread.

#### Scenario: Merging two option legs produces a combo trade

- **GIVEN** two closed option trades on the same symbol and account with different `conid` values
- **WHEN** the user merges them
- **THEN** the surviving trade SHALL have `is_combo=true`
- **THEN** the survivor SHALL be aggregated using the combo branch, leaving `entry_price`, `exit_price`, and `quantity` unset
- **THEN** the survivor's `pnl` and `net_pnl` SHALL be calculated from the leg prices like those of an imported combo trade. They SHALL be null when the opening legs are missing

#### Scenario: Merging trades on a single contract stays non-combo

- **GIVEN** two trades whose combined executions all share one `conid`
- **WHEN** the user merges them
- **THEN** the surviving trade SHALL retain `is_combo=false`
- **THEN** the survivor SHALL be aggregated using the standard entry/exit branch

#### Scenario: Differing asset class is permitted when the result is a combo

- **GIVEN** two trades on the same symbol and account with different `asset_class` values and different `conid` values
- **WHEN** the user merges them
- **THEN** the merge SHALL succeed and produce a combo trade

#### Scenario: Mismatched symbol or account is still rejected

- **GIVEN** two trades with different `symbol` or different `account_id`
- **WHEN** the user attempts to merge them
- **THEN** the merge SHALL be rejected

### Requirement: Single-leg closes without an opening of their own close the spread that holds the contract

The system SHALL match closing quantity for which the single-instrument matching finds no
opening against the open combo positions of the account that hold the same contract (`symbol`
and `conid`) in the opposite direction and were opened no later than the closing execution. It SHALL consume the oldest position first.
A broker order id SHALL NOT be required.

Closing executions that the single-instrument matching or the matching of whole combo orders
assigns SHALL be assigned as before. When a combo order finds too little open quantity only because
single-leg closes of this requirement took legs of a position with the same contracts that is not flat yet, those
closes SHALL NOT be matched against that position. They SHALL be offered to the other open positions and otherwise
follow the existing rules for closes without an opening. A position that single-leg closes have made flat SHALL
stay closed.
Quantity that no combo position takes SHALL follow the
existing rules for closes without an opening. Executions held by a closed metadata-protected
trade SHALL neither provide nor consume open quantity.

Each trade SHALL be linked to exactly the quantity it consumed. When a closed
metadata-protected trade or an unresolved manual stand-in holds the same contract, a closing
execution SHALL only be matched by this requirement when open combo positions can take all of
it. Quantities SHALL be compared after rounding to six decimals.

Prices in the scenarios are per share with multiplier 100 and commission 0. Opening prices
per leg are illustrative.

#### Scenario: Both legs closed with separate orders
- **GIVEN** a TLT 80/75 put spread opened on 2026-12-15 as one order: short 80 put at 0.40, long 75 put at 0.13
- **WHEN** the 80 put is bought back at 0.81 and the 75 put is sold at 0.02 on 2026-12-22 in two separate orders
- **THEN** exactly one TLT trade SHALL exist, with `is_combo=true` and all four executions linked
- **THEN** its `closed_at` SHALL be the time of the later closing execution and its `pnl` SHALL be -52.00
- **THEN** no trade with `entry_price = 0.001` SHALL exist

#### Scenario: Two open spreads share a contract
- **GIVEN** spread 1 (short 100 put at 1.00, long 95 put at 0.40) opened on day 1 and spread 2 (short 100 put at 1.00, long 90 put at 0.30) opened on day 2, one contract per leg
- **WHEN** one order buys back two 100 puts at 0.50, and two further orders sell the 95 put at 0.10 and the 90 put at 0.05
- **THEN** both spreads SHALL be closed, each with one of the two 100 puts, with `pnl` 20.00 for spread 1 and 25.00 for spread 2

#### Scenario: Only one of two spreads sharing a contract is closed
- **GIVEN** the two open spreads of the previous scenario
- **WHEN** one single-leg order buys back one 100 put
- **THEN** the execution SHALL be linked to spread 1 and both spreads SHALL remain open

#### Scenario: Combo order after a single-leg close
- **GIVEN** two identical spreads with one contract per leg, and the short leg of the older one bought back alone
- **WHEN** one combo order closes one contract of both legs
- **THEN** the younger spread SHALL be closed and the older one SHALL remain open with its long leg

#### Scenario: Stray single-leg close before the whole combo close
- **GIVEN** one open spread, short 54 put at 0.65 and long 48 put at 0.11
- **WHEN** a single-leg close of one 54 put arrives that belongs to a position never imported, and a later combo order closes both legs of the spread
- **THEN** the spread SHALL be closed by the combo order with four executions, as before this change
- **THEN** the single-leg close SHALL be a trade of its own with `entry_price = 0.001`

#### Scenario: Released close belongs to another spread
- **GIVEN** spread 1 (54/48.5 puts) opened on day 1 and spread 2 (54/45 puts) opened on day 2
- **WHEN** one 54 put is bought back alone on day 3 and a combo order closes the 54 and the 48.5 put on day 4
- **THEN** spread 1 SHALL be closed by the combo order, and the buyback of day 3 SHALL be linked to spread 2, which stays open with its 45 put

#### Scenario: Same spread opened again after it was closed leg by leg
- **GIVEN** a spread whose legs were closed one by one on days 3 and 4
- **WHEN** the same spread is opened again on day 5 and closed by a combo order on day 6
- **THEN** two closed combo trades SHALL exist, each with its own four executions

#### Scenario: Single position on the same contract
- **GIVEN** a single short 100 put opened at 0.90 and a spread that contains the same contract
- **WHEN** one 100 put is bought back at 0.50
- **THEN** the single trade SHALL be closed with `pnl` 40.00, as before this change, and the spread SHALL remain open

#### Scenario: Contract is reopened later
- **GIVEN** a spread with the 100 put whose legs were closed one by one
- **WHEN** the 100 put is later sold to open as a single leg at 0.60 and bought back at 0.20
- **THEN** a separate single-instrument trade with `pnl` 40.00 SHALL exist and the spread SHALL be unchanged

#### Scenario: Ratio spread closed in parts
- **GIVEN** an open spread with one short 500 put and two long 495 puts
- **WHEN** separate orders buy back the 500 put and sell the 495 puts one by one
- **THEN** the trade SHALL stay open until the last 495 put is sold and SHALL then be closed

#### Scenario: More contracts closed than open
- **GIVEN** an open spread with one short 100 put
- **WHEN** a single-leg order buys back three 100 puts
- **THEN** a share of one contract SHALL be linked to the spread
- **THEN** the other two contracts SHALL follow the existing rules for closes without an opening

#### Scenario: One expiry row for an open and a hand-closed spread
- **GIVEN** two identical spreads, the older one closed with `close_trade` and the younger one open only with its long leg
- **WHEN** the broker delivers one expiry row for two contracts of the long leg with a reported P&L of -20.00
- **THEN** the row SHALL stay unlinked, the younger spread SHALL stay open and the hand-closed spread SHALL be unchanged
- **THEN** later imports SHALL give the same result, and `close_trade` SHALL still be able to close the younger spread

### Requirement: A combo position is closed only when all its contracts are flat

A combo trade built by the import SHALL have `closed_at` set only when the open quantity of
every one of its contracts is zero. `closed_at` SHALL then be the time of its last closing
execution, and `pnl` and `net_pnl` SHALL follow the requirement "Combo P&L is calculated from
the leg prices".

While any contract is still open, `closed_at`, `pnl` and `net_pnl` SHALL be null. Closing
executions that have already happened SHALL be linked to the trade, and `commission` SHALL
include them.

#### Scenario: Only the short leg is bought back
- **GIVEN** an XLE 54/48.5 put spread expiring 2027-01-15, opened as one order: short 54 put at 0.64, long 48.5 put at 0.10
- **WHEN** only the 54 put is bought back at 0.08 on 2026-12-23
- **THEN** the trade SHALL remain open with `closed_at`, `pnl` and `net_pnl` null and the closing execution linked
- **THEN** no further XLE trade SHALL exist

### Requirement: Combo P&L is calculated from the leg prices

For every broker, the `pnl` of a closed combo trade SHALL be the gross result of its legs: for
each contract the difference between entry and exit price, times quantity and multiplier of the
leg, added up over all contracts. `net_pnl` SHALL be `pnl` minus the commission of all linked legs,
subtracted once. A P&L reported by the broker SHALL NOT be used as a value.

This SHALL apply to the import and to every re-aggregation, which SHALL give the same values.
When a closed combo trade still holds an open
contract, `pnl` SHALL cover only the closed quantity, with the oldest opening quantity closed
first.

Quantities SHALL be compared after rounding to six decimals. A manual leg that cannot be assigned
to a contract SHALL contribute the P&L the user stored on it. When an imported leg cannot be assigned
to a contract, a contract has only closing legs, or more is closed than was opened, `pnl` and
`net_pnl` SHALL be null. A broker value SHALL NOT take their place.

#### Scenario: Broker reports P&L after commission
- **GIVEN** a TLT 80/75 put spread: short 80 put at 0.30, long 75 put at 0.03, closed at 0.81 and 0.02, commission 1.00 per leg, reported P&L -53.00 and -3.00
- **WHEN** the import closes the trade
- **THEN** `pnl` SHALL be -52.00, `commission` 4.00 and `net_pnl` -56.00

#### Scenario: Broker reports no P&L or 0
- **GIVEN** the same executions without a reported P&L, or with 0
- **WHEN** the import closes the trade
- **THEN** the trade SHALL have the same `pnl` and `net_pnl`

#### Scenario: Import and re-aggregation agree
- **WHEN** a closed combo trade is re-aggregated without a change to its legs
- **THEN** `pnl`, `net_pnl` and `commission` SHALL stay the same

#### Scenario: Closing order shared by two spreads
- **GIVEN** two identical spreads opened at different prices and closed by one order
- **WHEN** either trade is re-aggregated after the import
- **THEN** both SHALL keep the `pnl` of their own prices and quantities, whichever share holds the reported P&L

#### Scenario: Manual leg without a contract is added in the web UI
- **GIVEN** a closed TLT spread with `pnl` -52.00 whose legs carry broker values of -53.00 and -3.00
- **WHEN** the user adds a manual leg without contract and P&L
- **THEN** `pnl` SHALL stay -52.00

#### Scenario: Shares of a divided execution do not add up exactly
- **GIVEN** a contract with two opened units and three closing shares of 0.66666667
- **THEN** the contract SHALL count as flat and its P&L SHALL be that of two units

#### Scenario: Merge of two closing legs without their opening
- **WHEN** two trades that hold only closing legs of different contracts are merged
- **THEN** the merged trade SHALL have no `pnl` and no `net_pnl`

#### Scenario: Shares and options in one combo
- **GIVEN** a covered call, long 100 shares at 150.00 and short one call at 5.00, closed at 155.00 and 2.00
- **WHEN** the import closes the trade
- **THEN** `pnl` SHALL be 800.00, with multiplier 1 for the shares and 100 for the call

### Requirement: Expired and exercised legs close like any other leg

A closing execution delivered by the broker with price 0 SHALL close its leg, with or
without a broker order id, whether it stands for an expiry, an exercise or an assignment.
The system SHALL NOT close a leg because its expiry date has passed, and SHALL NOT invent an
execution when the broker delivers none.

Shares that result from an exercise or an assignment SHALL be a trade of their own under the
single-instrument rules. They SHALL NOT be linked to the spread and SHALL NOT inherit its
documentation.

#### Scenario: Long leg expires after the short leg was bought back
- **GIVEN** the partly closed XLE 54/48.5 spread
- **WHEN** the broker delivers a closing row for the 48.5 put on 2027-01-15 with price 0 and no order id
- **THEN** the trade SHALL be closed on 2027-01-15 with `pnl` 46.00

#### Scenario: The whole spread expires worthless
- **GIVEN** an XLU 40/36 put spread, short 40 put at 0.30 and long 36 put at 0.07, with both legs open
- **WHEN** the broker delivers two closing rows on 2027-01-15 with price 0 and no order id
- **THEN** exactly one XLU trade SHALL exist, closed on 2027-01-15 with `pnl` 23.00

#### Scenario: Broker sends no expiry row
- **GIVEN** the partly closed XLE spread
- **WHEN** an import after 2027-01-15 contains no closing row for the 48.5 put
- **THEN** the trade SHALL remain open

#### Scenario: Long put is exercised
- **GIVEN** the partly closed XLE 54/48.5 spread
- **WHEN** 100 XLE shares were bought at 62.72 during the day, and the broker then delivers a closing row for the 48.5 put with price 0 and reported P&L 0, and a closing row that sells 100 XLE shares at 48.50 in the same second
- **THEN** the spread SHALL be closed at the time of the option row with four executions and `pnl` 46.00, so that the premium of the exercised put is part of its result
- **THEN** a separate closed XLE stock trade with `pnl` -1422.00 SHALL exist without journal, tags and playbook

### Requirement: Re-aggregation keeps an open spread open

Re-aggregating an open combo trade SHALL leave `closed_at`, `pnl` and `net_pnl` null while the
trade still holds an open contract. This SHALL apply to every trigger, such as
a corporate action, an edit of the trade, or a split, reassignment, detachment, deletion or
restoration of an execution. The merge of trades is an exception and SHALL keep its
existing behaviour. A trade with a leg that cannot be assigned to a contract SHALL keep the
existing behaviour as well, except after an edit of one of its legs, where an open trade stays open as today. Re-aggregation SHALL NOT reopen a closed combo trade because one of its
contracts is open.

#### Scenario: Corporate action on the symbol of an open spread
- **GIVEN** the partly closed XLE spread
- **WHEN** a corporate action for XLE is deleted and all XLE trades are re-aggregated
- **THEN** `closed_at`, `pnl` and `net_pnl` of the spread SHALL remain null

#### Scenario: Closed spread with an open contract
- **GIVEN** a spread that was merged with its buyback in the web UI and counts as closed with three legs
- **WHEN** the trade is re-aggregated by a corporate action
- **THEN** it SHALL remain closed with the same `closed_at` and `pnl`

#### Scenario: Spread built by hand from legs without a contract
- **GIVEN** an open combo trade with a manual equity leg (`pnl` 500) and a manual option leg (`pnl` -200), both without contract id and option terms
- **WHEN** the trade is re-aggregated
- **THEN** it SHALL have `pnl` 300, as before this change

#### Scenario: Merging two open legs
- **GIVEN** two open single-leg trades that were opened with separate orders
- **WHEN** the user merges them and an import then brings an unrelated execution
- **THEN** the merged trade SHALL still exist with both legs and `is_combo=true`, as before this change

### Requirement: Imports repair spreads that were closed leg by leg before

When the trade projection is rebuilt, the system SHALL apply these rules to all executions of
the account, including those imported earlier. A spread that is closed this way SHALL keep its
trade id and all user-supplied metadata. False single trades that were built from its closing
legs and carry no user-supplied metadata SHALL be removed. Those with user-supplied metadata
SHALL stay unchanged with their executions.

#### Scenario: Undocumented false single trades
- **GIVEN** the TLT spread is still open with journal, tag, note and playbook, and two undocumented trades with `entry_price = 0.001` hold its closing legs
- **WHEN** an import brings at least one new execution for the account
- **THEN** the TLT trade SHALL be closed with `pnl` -52.00 under its original id with unchanged journal, tag, note and playbook
- **THEN** the two false single trades SHALL no longer exist

#### Scenario: Documented false single trade
- **GIVEN** the same state, but the false trade of the 80 put has a journal
- **WHEN** an import brings at least one new execution for the account
- **THEN** that trade SHALL be unchanged and the TLT spread SHALL stay open with the closing execution of the 75 put linked

#### Scenario: Import without new executions
- **GIVEN** the state of the first scenario
- **WHEN** an import brings no new or released execution and does not request an overwrite
- **THEN** the trades SHALL stay as they are

#### Scenario: New spread on contracts of a closed documented spread
- **GIVEN** a closed, metadata-protected TLT 80/75 spread
- **WHEN** a new 80/75 spread is opened and its two legs are closed with separate orders
- **THEN** a second combo trade SHALL be created and closed, and the protected trade SHALL be unchanged

### Requirement: Option spreads have a net price

The system SHALL calculate `combo_units`, `net_entry_price` and `net_exit_price` for a COMBO trade whose active legs are all options, each time the trade is read. The values SHALL come from the stored leg prices and quantities, not from split-adjusted ones. Deleted legs SHALL NOT count.
Quantities SHALL be summed per contract and rounded to six decimals before they are used or compared.

- `combo_units` SHALL be the greatest common divisor of the opened quantities of the contracts.
- `net_entry_price` SHALL be the premium received minus the premium paid by the opening legs, divided by `combo_units`.
- `net_exit_price` SHALL be the same for the closing legs, and SHALL be `null` while the trade is open.

`combo_units` SHALL be an integer. The net prices SHALL be rounded to eight decimals and returned as plain decimal numbers without an exponent. A positive value SHALL mean credit and a negative value debit. `entry_price`, `exit_price` and `quantity` of the trade SHALL remain `null`.

#### Scenario: Credit spread closed with a debit

- **GIVEN** a COMBO trade that sold one 675 put at 2.02 and bought one 670 put at 1.35, and later bought the 675 put back at 2.10 and sold the 670 put at 1.37
- **WHEN** the trade is read
- **THEN** `combo_units` is 1, `net_entry_price` is 0.67 and `net_exit_price` is -0.73
- **THEN** `entry_price`, `exit_price` and `quantity` are `null`

#### Scenario: Debit spread closed with a credit

- **GIVEN** a call spread opened for a net debit of 4.56 and closed for a net credit of 2.61
- **WHEN** the trade is read
- **THEN** `net_entry_price` is -4.56 and `net_exit_price` is 2.61

#### Scenario: Expired spread

- **GIVEN** a credit spread opened at 1.90 whose legs both expired at a price of 0
- **WHEN** the trade is read
- **THEN** `net_exit_price` is 0 and not `null`

#### Scenario: Several spreads opened in two orders

- **GIVEN** two spreads on the same contracts, opened at net credits of 1.60 and 1.63 and closed at a net debit of 0.50 each
- **WHEN** the trade is read
- **THEN** `combo_units` is 2, `net_entry_price` is 1.615 and `net_exit_price` is -0.50

#### Scenario: Butterfly
- **GIVEN** a trade that bought one 100 call at 5.00, sold two 105 calls at 3.00 and bought one 110 call at 1.60
- **WHEN** the trade is read
- **THEN** `combo_units` is 1 and `net_entry_price` is -0.60

#### Scenario: Iron condor closed as two verticals
- **GIVEN** an iron condor opened in one order at a net credit of 1.50, whose put side was closed for a debit of 0.20 and whose call side was closed later for a debit of 0.40
- **WHEN** the trade is read after the first and after the second close
- **THEN** `net_exit_price` is `null` after the first and -0.60 after the second close

#### Scenario: Position that got a new leg later
- **GIVEN** a spread to which a third contract was added later, in the same trade
- **WHEN** the trade is read
- **THEN** the new opening leg counts towards `combo_units` and `net_entry_price`

#### Scenario: Divided execution
- **GIVEN** a contract opened with one unit and closed with three shares of 0.33333333
- **WHEN** the closed trade is read
- **THEN** the contract counts as fully closed and `net_exit_price` is set

#### Scenario: Price that does not divide evenly
- **GIVEN** three spreads opened for a total credit of 1.00
- **WHEN** the trade is read
- **THEN** `net_entry_price` is 0.33333333

#### Scenario: Leg with a later split
- **GIVEN** a spread whose underlying was split after the trade
- **WHEN** the trade is read
- **THEN** the net prices are those paid at the time

#### Scenario: Ratio spread

- **GIVEN** a trade that bought one contract at 3.00 and sold two contracts of another strike at 1.00
- **WHEN** the trade is read
- **THEN** `combo_units` is 1 and `net_entry_price` is -1.00

#### Scenario: Open spread and spread with one closed leg

- **WHEN** an open spread is read, whether none or only one of its legs has been closed
- **THEN** `net_entry_price` is set and `net_exit_price` is `null`

#### Scenario: Net prices explain the P&L

- **WHEN** a closed option spread has both net prices and its gross `pnl` was calculated from the leg prices
- **THEN** `(net_entry_price + net_exit_price) × combo_units × multiplier` equals the gross `pnl`, apart from the rounding of the net prices

### Requirement: Net price stays empty when it has no clear meaning

The system SHALL return `null` for `combo_units`, `net_entry_price` and `net_exit_price` when at least one of these is true:

- the trade is not a COMBO or has no active leg
- a leg is not an option, or cannot be assigned to a contract
- a leg marked as closing has the opening direction of its contract, because the contract was never opened in this trade or was later held the other way round
- the legs differ in multiplier or currency
- the opened quantity of a contract is not a whole number

`net_exit_price` SHALL also be `null` when the closed quantity of a contract differs from its opened quantity, even if the trade has a closing date. Reading the trade SHALL NOT fail in any of these cases.

#### Scenario: Covered call

- **WHEN** a COMBO trade with 100 shares and one short call is read
- **THEN** all three values are `null`

#### Scenario: Manual leg without contract details

- **WHEN** a COMBO trade contains an option leg without `conid`, strike and expiry
- **THEN** all three values are `null` and the trade is returned normally

#### Scenario: Closing leg without its opening
- **WHEN** a COMBO trade contains a closing leg of a contract that was never opened in this trade
- **THEN** all three values are `null`, and the closing price does not appear as an entry

#### Scenario: Contracts held in both directions
- **GIVEN** a credit spread and a later debit spread on the same two contracts, merged into one trade
- **WHEN** the trade is read
- **THEN** all three values are `null`, because the closing legs of the second spread would count as an entry

#### Scenario: Closing date although a quantity is left
- **GIVEN** a trade with two opened spreads of which one was closed, and which has a closing date after a merge
- **WHEN** the trade is read
- **THEN** `net_entry_price` is set and `net_exit_price` is `null`

#### Scenario: All legs deleted
- **WHEN** a COMBO trade whose legs are all deleted is read
- **THEN** all three values are `null`

### Requirement: Trade list shows net prices of option spreads

The trade list SHALL NOT get a further column. The columns `Entry Price` and `Exit Price` SHALL be titled `Entry` and `Exit`, so that the titles fit a price per share and a net price per spread. For an option spread the quantity column SHALL show `combo_units`, and the entry and exit columns SHALL show the net prices.

A net price SHALL appear as its absolute value with two to four decimals, followed by `Cr` for credit or `Db` for debit. Zero SHALL appear without a mark, a missing value as "—". Screen readers SHALL get the words "credit" and "debit" instead of the marks. The value SHALL stay on one line.

Price and mark SHALL use neutral text colours. This is a deliberate exception to `docs/DESIGN.md`, which lists net credit under the positive colour: next to the P&L column a green credit would look like a profit.

#### Scenario: Closed credit spread in the list
- **WHEN** the list contains a spread with `combo_units` 1, `net_entry_price` 0.67 and `net_exit_price` -0.73
- **THEN** its row shows quantity `1`, entry `$0.67 Cr` and exit `$0.73 Db`

#### Scenario: Price with three decimals
- **WHEN** the list contains a spread with `net_entry_price` 1.615
- **THEN** its entry column shows `$1.615 Cr`

#### Scenario: Expired spread in the list
- **WHEN** the list contains a spread with `net_exit_price` 0
- **THEN** its exit column shows `$0.00`

#### Scenario: Combo with shares in the list
- **WHEN** the list contains a covered call
- **THEN** quantity, entry and exit show "—"

#### Scenario: Single trade is unchanged
- **WHEN** the list contains a trade that is not a COMBO
- **THEN** its quantity, entry and exit look as before, without `Cr` or `Db`

