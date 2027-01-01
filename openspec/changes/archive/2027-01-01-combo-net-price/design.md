## Context

`Trade.entry_price`, `exit_price` and `quantity` are `NULL` for every combo (`2026-04-26-combo-positions`, D2). The import already sums the opening cash of a spread to derive LONG or SHORT, but does not keep the amount.

The trade list and the detail page both build their response in `TradeService._build_trade_reads_batch`. It loads the active legs of all trades of a page with one query, so the net price needs no further query there. Create, update, merge and partial close use the same function. MCP `get_trade` builds its own response and does not load legs today.

## Goals / Non-Goals

**Goals:**
- Show the net credit or debit of an option spread without opening the trade.
- Entry, exit and number of spreads explain the stored gross P&L exactly.

**Non-Goals:**
- A net price for combos with shares, such as covered calls. Whether the cost basis per share is the right figure there is a question of its own.
- Sorting or filtering by net price. A credit and a debit do not form one useful order, and it would need a stored column.
- Max loss, width or return on risk.
- A net price in the trade form, the chart, the merge preview, the trade picker, or other MCP tools than `get_trade`.

## Decisions

### D1: Separate fields, `entry_price` stays empty

`TradeRead` gets `combo_units`, `net_entry_price` and `net_exit_price`.

*Alternative:* fill `entry_price` and `exit_price`. Rejected: sorting, the risk figures on the detail page, the chart and MCP clients treat them as prices of one instrument with one direction. A spread at 0.26 would be mixed with shares at 62.72.

### D2: Calculated on read, not stored

The values follow entirely from the legs, which are already loaded. A stored copy would have to be kept in step by import, merge, split, detach, leg edits and migrations.

*Alternative:* columns on `trades`. Rejected as long as nobody needs to sort by them.

### D3: The sign carries credit and debit

A positive value is cash received (credit), a negative value is cash paid (debit), for entry and exit alike. For a closed spread this gives:

`(net_entry_price + net_exit_price) × combo_units × multiplier = pnl`

The user never sees the sign. The UI shows the absolute value with `Cr` or `Db`, and `$0.00` without a mark for an expiry at zero.

### D4: One spread is the greatest common divisor of the opened quantities

Two 690/685 spreads are 2 units of 1:1. A 1:2 ratio spread is 1 unit. A 1-2-1 butterfly, an iron condor and a strangle are 1 unit as well. This matches how brokers quote combo orders. The quantities are those opened over the whole life of the trade, so a spread opened in several orders shows the average per unit, and one that was closed and opened again in the same trade counts twice.

### D5: The exit price appears only when the trade is closed

A net price needs both legs. While one leg is still open, the exit of the other leg alone would look like the price of the spread. This follows the rule for the P&L of a combo, which is also empty until all contracts are flat.

### D6: Empty instead of doubtful

The spec lists the cases in which the values stay empty. Two of them need care in the code: `contract_positions` treats a closing leg as an opening one when the contract has no other leg, and it does not remove deleted legs. The new function therefore filters deleted legs first, and gives no values when a leg marked as closing ends up on the opening side. That also covers merged trades that held the same contracts in both directions: the P&L would still be right, but a closing price would be part of the entry. Without legs there is no divisor, so that case ends early.

### D7: Prices as traded

The calculation uses the stored leg values, not the split-adjusted ones that the response shows per leg. The P&L is based on the stored values too.

### D8: One function next to `combo_gross_pnl`

The function lives in `app/utils/open_contracts.py` and uses `contract_positions`, which already decides which leg opens and which leg closes a contract. The list, the detail page and MCP call the same function, so they cannot differ. MCP `get_trade` loads the active legs with one query, and only for combos.

### D9: Rounded to eight decimals

This is the precision of a stored leg price. A credit of 1.00 for three spreads becomes 0.33333333, so the identity in D3 holds exactly before rounding and within that rounding afterwards. The values are formatted without an exponent.

### D10: "Entry" and "Exit" instead of a new column

The user does not want a further column. The shorter titles fit a price per share and a price per spread, and they free the width that the marks need. The detail page says `Net entry` and `Net exit`, where there is room to be explicit.

*Alternatives:* signed values such as −0.73. Rejected: next to the P&L a minus reads as a loss. Colour for credit and debit, as `docs/DESIGN.md` suggests for net credit. Rejected for the same reason; the spec names the exception.

## Evidence

The rules were calculated read-only for all 36 combos in production on 2026-12-30. For all 32 closed combos the identity in D3 gives the stored P&L exactly. Four are open. None needed an empty value. Antigravity recalculated all figures and confirmed the formulas for butterflies, iron condors, strangles, calendars and uneven scaling.

| Trade | Units | Net entry | Net exit | Gross P&L |
|---|---|---|---|---|
| SPY 690/685, expired | 1 | 1.90 Cr | 0.00 | +190 |
| SPY 675/670 | 1 | 0.67 Cr | 0.73 Db | −6 |
| SPY 690/685, two orders | 2 | 1.615 Cr | 0.50 Db | +223 |
| QQQ call spread | 1 | 4.56 Db | 2.61 Cr | −195 |

## Risks / Trade-offs

- [Prices in one column mean different things: per share for single trades, per spread for combos] → The `Cr` or `Db` mark and the COMBO label tell them apart.
- [The API can sort by `entry_price`, where combos are empty] → Not affected. The list offers no sorting by entry, exit or quantity.
- [Spreads scaled in unevenly, for example 3 and 2 contracts, have an unusual unit] → The identity still holds, and quantity and price are shown together.
- [An exercised spread shows the net price of its option legs only] → Correct for the spread; the shares are a trade of their own.

## Migration Plan

Archive `close-combo-legs-individually` before this change, because both modify the `ExecutionSummaryCard` requirement and this delta builds on its text. No data migration. The fields are calculated on read. A rollback to the previous version removes them again.

## Open Questions

None.
