## 1. Tests first

- [x] 1.1 Add `backend/tests/integration/test_protected_split_families.py` with a helper that checks per trade: status, quantity, P&L, net P&L, opening and closing leg sums, and executions without a trade
- [x] 1.2 Cover shared sale and shared purchase with none, the first, the second and all trades documented, over two later imports
- [x] 1.3 Cover the open part documented and the closed part not, followed by the sale of the rest
- [x] 1.4 Cover the partial sale of an open documented trade in one and in several steps
- [x] 1.5 Cover the inherited documentation: one partial sale, two partial sales in one import, and a rest whose journal was changed before the next import
- [x] 1.6 Cover sales of 50, 25 and 25 in separate imports, documented through `TradeService.update_trade` so that propagation applies
- [x] 1.7 Cover two and three spreads closed by one order over at least four later imports and check that the row count stays constant
- [x] 1.8 Cover a position flip with the long or the short part documented, with the short open and closed, and a flip that closes two trades
- [x] 1.9 Cover purchase and sales in the same second
- [x] 1.10 Cover overwrite imports, an older purchase that arrives later, removed documentation, and a deleted documented trade
- [x] 1.11 Repeat 1.2 and 1.8 with one generic file and 1.2 with one Schwab file
- [x] 1.12 Confirm that the documented cases fail on the unchanged code and the undocumented ones pass

## 2. Split cleanup

- [x] 2.1 Add one repository method that finds protected families across split levels, keeps the rows of documented trades, replaces the other split rows by one remainder and returns the ids to exclude and the trades that hold a share
- [x] 2.2 Let `delete_split_children_for_account` and `restore_split_parents_for_account` skip these ids
- [x] 2.3 Resolve open and closed documented trades before the cleanup in `ImportService`, also for overwrite imports

## 3. Matching, conversion and linking

- [x] 3.1 Exclude holders of a share from the key lookup and the skip check; keep the skip check for documented trades without executions
- [x] 3.2 Supply order id, net cash and P&L share from the root for remainder rows, including the flip rule
- [x] 3.3 Order rows by time and root source id when protected families exist, remainder before the open documented row
- [x] 3.4 Keep the open rest of a partly sold documented trade and split its execution when linking
- [x] 3.5 Copy journal, playbook, rating and tags to a trade that is created from an execution of an open documented trade, and mark it as documented

## 4. Existing tests and docs

- [x] 4.1 Update the six unit tests with mocked calls (`tests/test_import.py` five, `tests/unit/test_import_service_overwrite.py` one) without weakening their other assertions
- [x] 4.2 Run the golden files, the sequential P&L regression and the full backend suite; golden files must not change
- [x] 4.3 Run ruff and `mypy --strict`
- [x] 4.4 Add a CHANGELOG entry
