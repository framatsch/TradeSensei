## Why

An options spread that was opened as one order is only closed in TradeSensei when it is also closed as one order. The user often cannot do that: when the far out-of-the-money long leg has no bid, the broker does not fill the combo close, so the user buys back the short leg alone and later sells the long leg, lets it expire, or exercises it. Today the spread then stays open forever and each closing leg becomes a false single trade with an entry price of 0.001.

`2026-08-15-protected-trade-rebuild-isolation` left this out on purpose ("Revisit as its own change if the manual workaround proves too costly"). This change revisits it. v1.27.1 and v1.28.0 covered neighbouring cases (spreads closed in several orders that each contain all legs, and the manual repair with `close_trade`), but not a close that contains only one leg.

## What Changes

- **A single-leg close that finds no opening of its own goes to the open spread that holds the contract.** Today exactly these executions become false 0.001 trades. Everything that is matched today stays matched the same way.
- **A spread is closed only when all its contracts are flat.** Until then it is open, with the closed legs attached and no realized P&L.
- **Expiry and exercise rows close their leg** like any other single-leg close. If the broker sends no row, nothing is closed and no price is invented. Shares from an exercise are a trade of their own.
- **When in doubt, nothing new is linked.** A close that the spreads can only take in part, while a hand-closed trade holds the same contract, keeps today's handling.
- **An open spread stays open when it is re-aggregated.** Today only leg edits are safe; a corporate action or an edit of direction or multiplier sets a close date.
- **The result of a spread is calculated from its leg prices, for every broker.** Today it adds up the values IBKR reports, which are already net of commission, and subtracts the commission again. The premium of an exercised put is missing as well.
- **IBKR commission credits reduce the cost** instead of counting as cost.
- **A data migration corrects the stored results** of all closed spreads, including documented ones.
- **Undocumented false single trades disappear** on the next import that brings a new execution. The spread keeps its id and documentation.

Left out on purpose after two reviews, see "Left out" in the design: rolls in one order, iron condors closed as two verticals, automatic merging of *documented* false single trades, and the handling of unmatched combo orders.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `combo-positions`: single-leg closes, expiry and exercise, when a spread counts as closed, and re-aggregation of open spreads.
- `pnl-calculation`: combos follow the price rule, commission credits, correction of stored results.
- `mcp-trade-editing`: results of `close_trade` and `edit_trade_leg` for spreads.
- `aggregation-integration-testing`: commission sign in the ground-truth script.
- `execution-overwrite-protection`: an open documented spread stays one trade and keeps the closing legs it holds.

## Impact

- **Backend:** `app/utils/parsers/aggregator.py`, `app/services/import_service.py` (order of the matching steps, anchor of a spread), `app/services/execution.py` (`_re_aggregate_trade`).
- **Broker adapters:** sign of the commission in `ibkr_xml.py`. Schwab and SnapTrade deliver neither order id nor contract id, so no spreads arise there and nothing changes.
- **Database, API and frontend:** no schema change, one data migration. `edit_trade_leg` refuses `pnl`. The totals row of `ExecutionSummaryCard` shows the P&L of the trade.
- **Existing data:** unprotected trades are rebuilt on the next import with new executions. Closed documented trades are only touched by the migration, which corrects P&L and commission of combos.
- **Precondition:** no code before the real Flex rows of 2026-12-29 have been read (tasks, section 0).
