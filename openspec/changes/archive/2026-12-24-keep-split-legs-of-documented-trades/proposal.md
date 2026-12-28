## Why

One broker execution can belong to several trades: 100 shares bought in two fills and sold in one go, or bought in one go and sold in parts. The import splits such an execution into one row per trade. That works as long as none of the trades is documented.

Once a trade is documented (journal, tag, playbook, note), two defects damage the data on v1.27.0:

1. **Shared execution, any later import.** The next import with any new execution, even in another instrument, deletes the share of the documented trade. Its sibling then receives the full quantity, or the execution stays without a trade. When one purchase is sold in parts, the sibling trade can be deleted together with its realised P&L. This affects closed and open documented trades, stocks and spreads.
2. **Partial sale of an open documented trade.** Buy 100, document the open trade, sell 50: the trade becomes closed with 50 and the other 50 disappear. The sale of the rest later stays without a trade.

Causes: the split cleanup before each rebuild ignores documented trades, and the open rest of a documented trade is skipped because it shares contract and opening time with that trade.

The first defect was reproduced by two independent test implementations. The second was found while challenging the first version of this spec, by a test and by an independent review.

## What Changes

- The share of a documented trade, open or closed, is never removed by the split cleanup. Everything else of the shared execution is merged into one remainder row and distributed again on each import.
- The remainder behaves in the aggregation like the matching part of the original execution: order id, net cash, P&L share, position in time, and the special case of a position flip.
- A documented trade that holds such a share no longer blocks or absorbs its sibling trades.
- When an open documented trade is sold in part, the rest stays open as its own trade and inherits journal, playbook, rating and tags.
- The change prevents the damage from the next import on. Checking or repairing existing trades is not part of it.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `execution-overwrite-protection`: split cleanup, overwrite import, isolation of protected trades, and matching of rebuilt positions.

## Impact

- `backend/app/repositories/execution.py`: handling of protected split families, about 80 lines in the prototype.
- `backend/app/services/import_service.py`: cleanup call, trade matching, conversion of remainder rows, linking of partly closed trades, about 80 lines in the prototype.
- `backend/app/repositories/trade_repository.py`: copy of the documentation to the open rest, about 20 lines in the prototype.
- `backend/app/utils/parsers/aggregator.py` and all broker adapters stay unchanged.
- Tests: new integration tests; six unit tests with mocked repositories need an update.
- No database migration, no API change, no frontend change.
- Accounts without documented trades are not affected.
