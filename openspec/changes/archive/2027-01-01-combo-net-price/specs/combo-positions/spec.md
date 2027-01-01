## ADDED Requirements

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

## MODIFIED Requirements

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
