## 1. Calculation

- [x] 1.1 Write failing unit tests for every scenario of the two net price requirements in `specs/combo-positions/spec.md`, plus strangle, calendar, uneven scaling (3 and 2), a contract closed and opened again, and more closed than opened
- [x] 1.2 Add the function next to `combo_gross_pnl` in `app/utils/open_contracts.py`, based on `contract_positions`, with the checks from design D6 before it
- [x] 1.3 Add a test that compares the net prices with `combo_gross_pnl` for generated combos of two to four contracts, including several units and ratios

## 2. API and MCP

- [x] 2.1 Add `combo_units`, `net_entry_price` and `net_exit_price` to `TradeRead` (`int`, `Decimal`, `Decimal`, all nullable) with descriptions that explain the sign
- [x] 2.2 Set them in `TradeService._build_trade_reads_batch` from the stored executions, and test that the number of queries does not grow
- [x] 2.3 Test list and detail endpoints, including a spread with a later split, where the net price must stay as traded
- [x] 2.4 Return the fields and `is_combo` from the MCP tool `get_trade`, load active legs only for combos, update its description, and test that REST and MCP agree
- [x] 2.5 Regenerate the frontend API types with `/openapi-sync` and add the fields to the hand-written `Trade` in `frontend/lib/types.ts`

## 3. Frontend

- [x] 3.1 Add one shared component for net prices (`Cr`, `Db`, zero, missing, two to four decimals, text for screen readers, neutral colour, no line break) with tests
- [x] 3.2 Show units and net prices in `TradeRow`, rename the columns to `Entry` and `Exit`, and adapt `frontend/tests/specs/trades.spec.ts`
- [x] 3.3 Show them in `TradeCard`
- [x] 3.4 Show them in a line above the instrument rows of `ExecutionSummaryCard`
- [x] 3.5 Add component tests for a closed spread, an open spread, an expired spread, a covered call and a single trade
- [x] 3.6 Extend the help texts for entry price, exit price and quantity in `frontend/lib/help-content.ts`
- [x] 3.7 Look at list, card and detail page in both themes, on desktop and at 375 px

## 4. Completion

- [x] 4.1 Run the backend and frontend test suites, `mypy --strict`, ruff, `tsc` and ESLint
- [x] 4.2 Compare the results with the production figures in `design.md`, on a local copy — *done on a copy of the local development database: all 8 spreads with complete legs give the stored P&L exactly, two closed trades without closing legs have no net exit; the SPY figures come from rebuilt trades, not from a current production copy*
- [x] 4.3 Note the colour exception in `docs/DESIGN.md`
- [x] 4.4 Add a CHANGELOG entry under Unreleased and update the user documentation if it describes the trade list
