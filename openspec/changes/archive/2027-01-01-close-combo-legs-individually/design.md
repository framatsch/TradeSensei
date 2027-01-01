## Context

An import turns broker rows into `logical_executions` and then rebuilds the account's trades from all of them. `build_combo_positions` takes the orders with at least two contracts. Everything else goes to the FIFO aggregator.

A closing order is matched only against open spreads with the same set of contracts. A single-leg close never reaches that code. FIFO finds no opening for it, because the opening belongs to the spread, and builds a closed trade with the placeholder entry price 0.001. A probe on v1.29.2 with the executions of a real XLE spread confirmed this: the spread stays open and two such trades appear.

What the brokers deliver:

| | Order id | Contract id | P&L on closes | Expiry |
|---|---|---|---|---|
| IBKR Flex | yes, empty on expiry | yes | `fifoPnlRealized` | `BookTrade` row: price 0, marker `C`, P&L filled |
| Generic | yes | yes | reported value, or 0 if missing | as supplied |
| SnapTrade | no | no | 0 | price 0, marker `C` |
| Schwab | no | no | 0 | only rows of type `TRADE` are imported |

The IBKR expiry row is confirmed by eight real rows of a 2025 export. Exercise rows have not been seen yet.

## Goals / Non-Goals

**Goals**
- A spread whose legs are closed one by one is one trade with the right state and P&L.
- Existing false trades without documentation repair themselves.
- Every execution that is matched correctly today is matched the same way afterwards.

**Non-Goals**
- Everything under "Left out".
- A "partially closed" marker in the UI, closing expired legs without a broker row, and grouping spreads that were *opened* with separate orders.

## Decisions

### D1. Only orphan closes reach the new rule

FIFO decides first, exactly as today. Only the closing quantity for which it finds no opening ("orphan close") is offered to the open spreads. What the spreads do not take becomes a 0.001 trade as before.

Steps of the rebuild:

1. Run FIFO over the same input as today, including the seeds of open documented trades, and collect the orphan closes as execution id and quantity. This run ignores `protected_contracts`, because that filter would hide the closes of a new spread on the contracts of a closed documented one. Its log messages are suppressed, otherwise each would appear twice.
2. Run `build_combo_positions` with these orphan closes as closing groups of one contract each, in time order together with the spread orders. At the same time, openings come before closings.
3. Run FIFO again without the quantity the spreads took. This run creates the trades and uses `protected_contracts` as today. A row that was taken completely is dropped. A row that was taken in part keeps the proportional quantity, commission, P&L and EUR P&L, always calculated from the original row: the orphan trade of step 1 has no P&L when it is only a remainder.

Orphan closes never enter the handling of unmatched combo orders. That branch would warn about each of them and attach it to the only open spread of the symbol, which could then never close.

In a random test of the second review (3,756 sequences with flips, rows without a marker, equal times and corporate actions) removing orphan quantity left every other FIFO trade identical.

*Alternative, first draft of this change:* one list of open quantities for spreads and single positions inside `build_combo_positions`. Both reviews rejected it: the builder would have to predict what FIFO does with flips, rows without a marker and corporate actions, and an error there would change trades that are right today.

### D2. Open quantity per contract

`_OpenComboPosition` keeps the open quantity and the direction of each contract instead of `remaining_units`.

- A spread order with equal legs can close as many whole units as the contract with the least open quantity allows. As long as no leg was closed alone, this is the same result as today.
- A ratio spread, or a ratio order, keeps today's rule: only a whole order that equals the untouched position matches.
- An orphan close reduces only its own contract, in any spread including ratio spreads.

An orphan close goes to the oldest spread that was open at that time and still holds the contract in the opposite direction. The broker does not say which spread was meant when two share a contract. The total is right in either case.

**A whole combo close wins over an orphan close.** An orphan close can belong to a position whose opening was never imported. If it took a leg of the only matching spread, the later combo order that really closes this spread would find nothing, although it is matched today. When a combo close finds too few units only because of orphan closes on a spread that is not flat, the pairs of these closes and that spread are excluded and the matching runs again from the start. The excluded close is then offered to the next spread by the normal rule. The same repetition enforces D4: a close on a protected contract that the spreads took only in part is excluded completely. Exclusions only grow, so the repetition ends.

*Alternative, third review:* match all combo orders before the orphan closes. Simpler, but wrong when a spread was closed leg by leg, opened again and then closed by a combo order: that order would go to the first spread, and the legs would be too old for the second.

"Used up" is decided after rounding to six decimals, as `_COMBO_UNIT_DECIMALS` does today: three stored thirds add up to 0.99999999.

### D3. What an open documented spread holds is settled first

`_reserve_fixed_closes` does this today for whole units of spread orders. It must also cover single closing legs and ratio spreads. Otherwise the second import would offer the already linked buyback again. Held closing legs are taken out before step 1.

`TradeCreate` carries neither strike nor expiry nor option type. The contract of a held leg without `conid` is therefore resolved on the `LogicalExecution` rows with `identify_contracts`, and a leg without a marker counts as closing when its direction is opposite to the opening.

Closed documented trades stay out of the matching, as today. A spread closed with `close_trade` neither reopens nor takes a second close.

The rule that a partial sale turns a documented trade into the closed part applies to single instruments only. A spread is never divided.

### D4. No partial link

The trade-link backfill links the whole execution when only one trade uses it. Usually the rest forms a second trade and the execution is divided. It does not when FIFO suppresses the rest, because a closed documented trade or a manual stand-in holds the same contract. The spread would then hold more closing than opening quantity.

An orphan close on such a contract is therefore only offered when the open spreads can take **all** of it. Otherwise it keeps today's handling. The spread stays open and can be closed with `close_trade`.

*Alternative:* store the rest as a share without a trade. Both reviews showed that this breaks `_validate_split_backfill_consistency`, reports the share as a fault on every import, and changes single-instrument trades. Too much risk for a rare case.

### D5. Re-aggregation keeps an open spread open

`_re_aggregate_edited_trade` already does the right thing for leg edits: a spread that was open and still holds a contract stays open. The other callers get the same behaviour, with one exception.

- It never reopens a closed spread. A closed spread with an open contract is an allowed state (`mcp-trade-editing`, "Marked as closed with an open contract"), and a corporate action must not change it.
- **It applies only when every leg can be assigned to a contract.** Spreads built by hand can have legs without `conid` and option terms. `has_open_contract` counts those as open, so they would never close. They keep today's behaviour. Leg edits are not affected by this limit.
- **Merging keeps today's behaviour** and closes the trade. A merged spread whose legs were opened with separate orders cannot be recognised by the import. If it stayed open, the next import would take it apart again. The existing test `test_close_trade_that_was_merged_in_web_ui` relies on this as well.

### D6. Exercise and assignment

The option row closes its leg like an expiry row. The shares are a separate single-instrument trade without the documentation of the spread.

IBKR reports P&L 0 for the exercised option and puts its premium into the result of the shares. With D8 the premium stays in the spread, where it was paid, and the shares are calculated from their prices. Both together equal the broker total.

### D7. Repair through the normal rebuild

No migration script. The next import with a new execution closes the spread under its old id, because the id follows its earliest execution. On equal times the id of the execution decides today, so the false trade could win. The anchor of a spread therefore prefers an opening execution. Undocumented false single trades are removed by the existing cleanup.

A false single trade **with** documentation is a closed protected trade and stays. Its spread stays open. The user repairs this with `close_trade` and `closing_trade_ids`, or with a merge in the web UI.

On 2026-12-29 the false trades of the XLE and XLU buybacks had no documentation. They must not get any before the repair.

### D8. Combo P&L from the leg prices

Today a combo adds up the P&L the broker reports and then subtracts the commission. IBKR's `fifoPnlRealized` is already net, so the commission is counted twice: all 29 closed combos of both IBKR accounts are wrong. Schwab and SnapTrade report 0, so a combo there would have no result at all. `pnl-calculation` already forbids the broker value; the combo code was never changed.

One pure function in `app/utils/open_contracts.py` calculates the gross result for import, re-aggregation and tests. It works per contract with the existing `ContractPosition`, oldest opening first. For a flat contract this equals the signed cash flow of the legs.

- `build_combo_positions` calls it with the legs linked to the position, so a divided closing row needs no share of the broker P&L.
- `_re_aggregate_trade` calls it for combos. Both use the quantities of the broker rows without adjustment for corporate actions, as the import does today. The existing adjustment would apply a stock split to the options of the same symbol as well.
- A manual leg without a contract adds the value the user stored on it; spreads built by hand rely on that (`test_combo_trade_reaggregation_sums_broker_pnl`). An imported leg without a contract, a contract without an opening leg, and an overclosed contract give no result. Broker values never return, so a leg added in the web UI cannot make the result jump.
- `ContractPosition` treats the first leg of a contract with only closing legs as its opening. The price function has to recognise this case itself. Quantities are compared after rounding to six decimals, also in `has_open_contract`.
- `split_execution` and `merge_executions` copy strike, expiry, option type and marker, so that a leg without `conid` keeps its contract.
- `close_trade` accepts a closing trade whose leg has no broker P&L, because the value is no longer needed. This is the case for every exercised leg.
- `edit_trade_leg`: `pnl` is refused for spreads as well, and a changed opening price now changes the result. The warning that it does not is removed.
- `ExecutionSummaryCard` shows the P&L of the trade instead of the sum of the broker values. The values per leg stay as information.

*Alternative:* keep the broker sum and subtract no commission. Smaller, but wrong for brokers that report 0, for an exercise (premium missing) and for divided executions, and it needs to know per broker whether the value is net.

### D9. Commission with its sign

The IBKR parser stores `abs(ibCommission)`, so a credit becomes a cost. It now stores the reversed sign. `BrokerRawTransactionCreate.commission` and `TradeCreate.commission` have to allow negative values. `_validate_split_commissions` compares absolute values, because a share of a credit is larger than the credit itself (-0.05 > -0.10). `_create_split_remainder` clamps the rest at 0 and has to clamp towards the sign of the original instead. The web UI shows a credit as `-$0.10`. The API for manual legs and the generic format keep their limit of 0.

### D10. One data migration for the stored results

Closed documented trades are never rebuilt by an import. 14 of the 29 wrong combos are documented, and without a migration the two groups would show different values. The migration is data-only (Alembic, like `68fc73e060bd`), idempotent, and changes only `commission`, `pnl` and `net_pnl`, plus the sign of commission credits (four broker rows on 2026-12-30). Deleted originals of divided executions are corrected as well, because the next import restores them. Single trades with a credit are corrected too, because documented ones are never rebuilt. It contains its own calculation in SQL or plain Python, because a migration must not depend on application code that changes later. Combos with a corporate action during the holding period are skipped and logged.

`downgrade` does nothing.

## Precondition

On 2026-12-29 the user exercised the long puts XLE 48.5 and XLU 36 in the paper account and bought the short shares back the same day. The Flex rows are expected with the import of 2026-12-30. Before any code is written, these questions are answered from the raw rows:

1. Is the exercise a `<Trade>` row, or does it only appear in another section such as `<OptionEAE>`, which the parser does not read? Which `transactionType` has it, and has it marker `C`, price 0 and an empty order id? For a price of 0 with a type other than `BookTrade` the parser calculates a price from the cost.
2. Which P&L does the option row report? Is the premium part of the cost basis of the shares?
3. Which marker, price, time, P&L and order id has the stock row? If option and stock row share an order id, today's code treats them as a spread order and links neither.
4. Is the exercise booked later than the buyback of the shares? An expiry was booked at 16:20 New York time, while the buyback was a normal order during the day. A probe gave one closed trade in the right order, and one closed trade when the buyback has marker `O` and the exercise row marker `C`. When the buyback has marker `C` and comes before an exercise row with marker `O`, it gave **a false closed trade and 100 short shares that stay open**.
5. Do the option rows carry a `transactionID` and a time? The fallback id contains symbol, time and quantity, but not the contract, so two legs of one underlying that expire together would collide. A row without a time counts as midnight.

**Answers from the Flex export of 2026-12-30** (period 2026-12-01 to 2026-12-29, 110 rows, all with an own `transactionID`):

1. Yes, a `<Trade>` row: `BookTrade`, note `Ex`, marker `C`, price 0, empty `brokerageOrderID`. The parser reads it like an expiry row.
2. The option row reports P&L 0. The premium including its commission is in `fifoPnlRealized` of the stock row (XLE -1435.12 = -1423.10 - 12.02, XLU -740.83 = -737.07 - 3.76). TradeSensei would lose 12.02 and 3.76 USD.
3. The stock row is a `BookTrade` with note `Ex`, marker `C`, the strike as price, the same second as the option row, and an empty `brokerageOrderID`. The two rows are not taken for a spread order.
4. Yes. The shares were bought at 10:48 with marker `O`, the exercise is booked at 16:20 with marker `C`. An import of the export into a copy of production on v1.29.2 gave one closed share trade each and no open remainder.
5. Yes, `transactionID` and time 16:20:00 are present on all exercise and expiry rows.

**Decided by the user on 2026-12-30:** the combo P&L is calculated from the leg prices for every broker, and commission credits are corrected (D8, D9). For XLE, spread 43.21 and shares -1423.10 add up to -1379.89, exactly the broker total.

If an answer needs a rule that this spec does not contain, the spec is extended and shown to the user before the implementation starts.

## Left out

| Topic | Why |
|---|---|
| Rolls in one order | Today all legs stay unlinked with a warning. A leg that closes and opens at once (`C;O`) would create a new false trade |
| Iron condor closed as two verticals, ratio order after one leg was closed alone | Not needed for the real case. Stays open with the existing warning; `close_trade` repairs it |
| Attaching an unmatched combo close to the only open spread of the symbol | Existing behaviour, covered by tests, independent of this change |
| Moving the documentation of false single trades automatically | High risk: a part of an execution can belong to two spreads. The user can do it deliberately with `close_trade` or a merge |
| Broker P&L on shares of divided executions | The first share still holds the whole reported value until the next rebuild. With D8 no trade uses it any more; only the information per leg is affected |
| EUR values of combos | Never filled today, stays that way |

## Evidence

An earlier prototype of a wider version ran on v1.27.0. It says nothing reliable about this version. Two independent reviews of the wider version led to this reduced one, and a second round of both confirmed its approach. A third round (Antigravity, 2026-12-30) covered D8 to D10. Its findings were checked in the code and are included.

Check of the implementation on 2026-12-30 with a local copy of production and the Flex export: the migration changes exactly the 29 closed combos. Their net P&L equals the sum of the broker values; two META spreads that share a closing order differ by 0.95 each and agree together. After the import of the export, GLD, IBIT, QQQ, TLT, XLE and XLU equal the broker totals. SPY differs by 188.44, because the expiry of the 690/685 spread is held by two protected false trades. `close_trade` moves them into the spread, and the account total is then -1904.076, as the broker reports. A second import changes nothing.

A review of the code by Antigravity on the same day found two matching errors that the tests had missed: a combo order was only partly matched after single closes of both legs, and a closed ratio spread disturbed later spreads with the same contracts. Both are fixed and have their own tests, and the harness now covers several units. The comparison above was repeated afterwards with the same result.

## Risks / Trade-offs

- [Two FIFO runs give different results] → The second run only lacks the quantity the spreads took. A test compares all golden files: without an orphan close on a spread contract, nothing may change.
- [An orphan close belongs to a position whose opening was never imported, while a spread holds the same contract] → It is linked to the spread. The broker nets both positions as well, so they cannot be told apart.
- [Two spreads share a contract] → The older one is closed first. The distribution can differ from the user's intention, the total cannot.
- [A late broker row for a hand-closed leg closes the same contract in a younger spread] → Existing behaviour for single trades (`mcp-trade-editing`, "Another trade holds the same contract"), now also for spreads, if they can take the whole row (D4).
- [Tests that build false single trades by an import] → In `test_trade_edit_service.py` this is `_open_spread_with_buyback` and every test that loads `BUYBACK` or `SALE` and then expects a trade of its own. They must create the false trade directly, because `close_trade` still has to handle existing ones. The expectations of these tests stay.

## Migration Plan

1. Back up the database.
2. Import a copy of the paper account into a local database with the old and the new version and compare every trade.
3. Deploy. No schema change; the data migration of D10 runs with the deployment. All closed combos then show other values than before. Compare them with the backup.
4. The repair happens with the next import that brings a new execution.

Rollback: deploy the previous version. Values changed by the migration come back only from the backup. The next import rebuilds unprotected trades the old way.
