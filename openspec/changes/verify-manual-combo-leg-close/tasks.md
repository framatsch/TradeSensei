Read `.opencode/agents/test-writer.md` first. Only add tests. Do not change any file under `backend/app`.

## 1. Test file

- [ ] 1.1 Create `backend/tests/integration/test_manual_combo_leg_close.py`; reuse `_PUT_SPREAD_OPEN_XML`, `_seed`, `_attach_all_metadata` and `_assert_all_metadata_preserved` from `test_open_protected_trade_close.py`
- [ ] 1.2 Add small helpers: one Flex row for a closing leg, one unrelated opening row on another symbol, and one check for the repaired trade (id, `is_combo`, close date, `pnl`, `net_pnl`, linked legs)

## 2. Scenarios with the numbers from the spec

- [ ] 2.1 State after the short leg was closed separately
- [ ] 2.2 Way A: buyback and expiry imported, merge, later import
- [ ] 2.3 Way B: merge after the first leg, manual leg, expiry import with exactly one warning, later import
- [ ] 2.4 Way B without a P&L value on the manual leg
- [ ] 2.5 Way C: both legs closed with separate orders, merge, later import
- [ ] 2.6 In every follow-up import, assert that a new raw execution was inserted, so that the rebuild really ran

## 3. Checks

- [ ] 3.1 For ways A, B and C, change one expected value, see the test fail, and undo the change
- [ ] 3.2 Run the new file together with `test_open_protected_trade_close.py` and `test_merge_trades.py`, plus the linters
- [ ] 3.3 Confirm with `git diff --stat` that nothing under `backend/app` and no existing test changed
