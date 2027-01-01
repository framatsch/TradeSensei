## Why

Every combo trade shows "—" for entry price, exit price and quantity. That was decided when combos were built for shares plus options, where an average price over different instruments means nothing. Option spreads were added to the same model later and took over the empty fields.

For an option spread there is a price that traders use all the time: the net credit or debit per spread. Today the user has to open the trade and work it out from the legs.

## What Changes

- Option spreads get three calculated values: the number of spreads, the net entry price and the net exit price per spread. Each price is marked as credit or debit.
- The trade list, the mobile trade card and the trade detail page show these values. The list gets no further column: the columns `Entry Price` and `Exit Price` are renamed to `Entry` and `Exit` and show the net price for a spread.
- The MCP tool `get_trade` returns the same values.
- This covers every combo that consists only of options: verticals, butterflies, iron condors, strangles, calendars and ratio spreads, with any expiry. Combos that contain anything else keep showing "—".
- `entry_price`, `exit_price` and `quantity` of a combo stay empty. No stored data changes, and there is no migration.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `combo-positions`: adds the net price of option spreads, how it is calculated, when it is left empty, and where it is shown.
- `trade-list-mobile-ui`: the trade card of an option spread shows the net prices.
- `mcp-resource-loaders`: `get_trade` returns the net prices.

## Impact

- **Backend:** a pure function in `app/utils/open_contracts.py`, three read-only fields in `TradeRead`, `TradeService._build_trade_reads_batch`, MCP `get_trade`.
- **Frontend:** `TradeRow`, `TradeCard`, `ExecutionSummaryCard`, `lib/types.ts`, the generated API types, one shared formatter, and the help texts for entry and exit price.
- **API:** only new nullable fields, so existing clients keep working.
- **Not affected:** import, P&L, stored trades, sorting and filters.
- **Order:** `close-combo-legs-individually` is implemented but not archived, and changes the same requirement for the `ExecutionSummaryCard`. It has to be archived first.
