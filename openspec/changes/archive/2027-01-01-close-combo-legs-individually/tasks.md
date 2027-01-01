Read `.opencode/agents/backend-engineer.md` and `.opencode/agents/test-writer.md` first. Write each test before the code it covers and see it fail.

## 0. Precondition: real Flex rows (from 2026-12-30)

- [x] 0.1 Read the raw rows of XLE and XLU from 2026-12-23 and 2026-12-29 and answer the five questions of the design section "Precondition"
- [x] 0.2 Settle the P&L of an exercised leg (design D6) and, if needed, the order of rows of one day. Show the user every rule that has to be added, and wait for the answer
- [x] 0.3 Build an anonymised fixture from these rows (no account id, invented order, trade and execution ids). Write the expected trades by hand before running it
- [x] 0.4 Run the full backend suite on the unchanged branch and note the result

## 1. Matching

- [x] 1.1 Add failing tests in `backend/tests/test_combo_builder.py` for the `combo-positions` scenarios with the numbers from the spec
- [x] 1.2 Collect orphan closes with a first FIFO run that includes the seeds (design D1). Test that the input objects are unchanged, no message is logged twice, and a partly taken row is divided proportionally
- [x] 1.3 Replace `remaining_units` in `_OpenComboPosition` by the open quantity per contract (D2). `test_combo_partial_close.py` and `test_combo_partial_close_harness.py` stay green; expectations change only where the test data has broker values that contradict its prices
- [x] 1.4 Match orphan closes as groups of one contract in `build_combo_positions`, openings before closings at equal times, never through the unmatched-order branch, and pass the rest to the second FIFO run. Repeat the matching without the pairs that block a whole combo close (D2)
- [x] 1.5 Take single closing legs of open documented spreads out before the first run, including ratio spreads and legs without `conid` or marker (D3)
- [x] 1.6 Extend the reference model in `test_combo_partial_close_harness.py` to single-leg closes. Compare all orders of closes for up to three spreads with shared contracts, and check that quantity, commission and P&L add up to the input

## 2. Linking

- [x] 2.1 Add failing integration tests: one expiry row of two contracts for an open and a hand-closed spread, and the same with a manual stand-in
- [x] 2.2 Offer an orphan close on such a contract only when the spreads can take all of it (D4). The backfill code stays unchanged
- [x] 2.3 Prefer an opening execution as anchor of a spread in `_resolve_anchor_trade_ids` (D7). Test with a false trade in the same second as the opening
- [x] 2.4 Import three more times with unrelated executions. Links, number of executions and P&L must not change

## 3. Re-aggregation

- [x] 3.1 Add failing tests for corporate action, direction edit, split, reassign, detach, delete and restore on an open and on a partly closed spread
- [x] 3.2 Add tests that a closed spread with an open contract stays closed, and that a merge still closes the trade. `test_execution_api.py` (combo from manual legs) and `test_re_aggregate_trade_combo_uses_broker_leg_pnl_only` stay unchanged and green
- [x] 3.3 Move the rule of `_re_aggregate_edited_trade` into the shared path, with the exceptions from D5

## 4. Combo P&L and commission

- [x] 4.1 Add failing unit tests for the price function: net broker values, no broker values, shares with options, ratio spread, partly closed contract with two opening prices, missing opening, overclosed, leg without a contract, corporate action
- [x] 4.2 Add the function and use it in `build_combo_positions` and `_re_aggregate_trade` (D8). Test that import and re-aggregation give the same values, also for a closing order shared by two spreads
- [x] 4.3 Commission with its sign in `ibkr_xml.py`, the two schemas, `_validate_split_commissions`, `_create_split_remainder` and the ground-truth script (D9). Test a divided execution with a credit through a complete import
- [x] 4.4 Adjust `close_trade` and `edit_trade_leg` and their tool descriptions. Changed expectations in `test_trade_edit_service.py` only where the live spec changes (-1.30 becomes 0)
- [x] 4.5 Totals row in `ExecutionSummaryCard` and display of a commission credit, with component tests
- [x] 4.6 Data migration (D10) with an integration test: documented and undocumented combo, credit, share of a divided execution, user-changed execution, leg without a contract, second run changes nothing

## 5. End-to-end imports

- [x] 5.1 Add integration tests with synthetic Flex XML, each with and without overwrite: documented spread closed over two imports, expiry without order id, exercise with shares, undocumented false trades repaired, documented false trade unchanged, import without new rows, new spread on the contracts of a closed documented spread, late expiry after `close_trade`
- [x] 5.2 Import the fixture of 0.3 in one file, day by day, and twice. The trades must be the same each time
- [x] 5.3 In `test_trade_edit_service.py`, create the false trades directly in `_open_spread_with_buyback` and in every test that gets one by loading `BUYBACK` or `SALE`. All expectations stay, except those of 4.4

## 6. Regression and documentation

- [x] 6.1 Run the golden master tests. Only P&L, net P&L and commission of combos may change. Check each difference by hand calculation before regenerating a file
- [x] 6.2 Run the full backend suite, `mypy --strict` and the linters, and compare with 0.4
- [x] 6.3 Import a copy of the paper account into a local database with the old and the new version and compare every trade. All results, single trades included, plus the open positions have to agree with the broker totals of the Flex export. Do not touch production
- [x] 6.4 Add the CHANGELOG entry (`.opencode/agents/changelog-writer.md`)
