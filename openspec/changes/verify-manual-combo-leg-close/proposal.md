## Why

In the IBKR paper account an options spread sometimes cannot be closed as one order, because the far out-of-the-money long leg has no bid. The user then closes the short leg alone and closes the long leg later or lets it expire. The import keeps the spread open and builds single trades from the closing legs.

The user can repair this by hand with functions that exist today: merge the trades, and add a closing leg manually if needed. Import and trade building stay as they are. This change adds regression tests, so that a later change does not break the manual way unnoticed.

## What Changes

- New integration tests for three ways to close a spread leg by leg and repair it by hand:
  - **A:** the short leg is bought back, the long leg expires, then the user merges.
  - **B:** the user merges after the first leg and adds the second closing leg by hand; the expiry arrives later.
  - **C:** both legs are closed with separate orders, then the user merges.
- Each test also runs a later import that rebuilds the trades and checks that the repaired trade does not change.

No application code, import, aggregator, database, API or UI change.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `combo-positions`: adds a requirement that describes today's behaviour of the manual repair. Nothing about the behaviour changes.

## Impact

- **Tests:** one new file, `backend/tests/integration/test_manual_combo_leg_close.py`.
- **Relation to `close-combo-legs-individually`:** that change is an alternative and stays untouched. It would make the import close such spreads itself. If it is implemented later, the import steps of these tests no longer apply and the tests must be adapted.
