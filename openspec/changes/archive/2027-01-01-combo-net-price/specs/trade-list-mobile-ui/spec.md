## MODIFIED Requirements

### Requirement: Trades list mobile layout reference
On viewports below `lg` (`< 1024px`), the Trades list page (`/dashboard/trades`) SHALL follow the reference wireframes below. The desktop layout (`lg+`) SHALL remain unchanged. The wireframes are the visual contract for implementation and UI review (mobile baseline viewport `375×812`).

```text
List (default)
+------------------------------------------+
| Trades                     [+ New Trade] |
+------------------------------------------+
| [⚙ Filter (3)]  View: Swing A+   [Clear] |   filter trigger row
| [Sort: Closed ↓            v]  [Select]  |   list toolbar
+------------------------------------------+
| AAPL ⧉ [▲ LONG] STK          +$412.50    |   TradeCard (tap → detail)
| 100 @ $182.40 → $186.52                  |
| Oct 24 → Oct 25 · IBKR Main              |
| [Breakout] [FOMO]                  💬 2  |
+------------------------------------------+
| SPY  COMBO                     -$88.40   |
| 2 @ $4.10 Cr → $4.54 Db                  |
| Oct 25 → Oct 25 · IBKR Main        💬 +  |
+------------------------------------------+
| TSLA [▼ SHORT] STK  [Open]          —    |
| 50 @ $251.10 → —                         |
| Oct 28 → — · Schwab                      |
+------------------------------------------+
| 128 total trades        Rows [20 v]      |
|        [‹ Prev]   Page 2   [Next ›]      |
+------------------------------------------+

Selection mode
+------------------------------------------+
| [x] Select all on page          [Done]   |
+------------------------------------------+
| [x] AAPL [▲ LONG] STK        +$412.50    |
|     100 @ $182.40 → $186.52              |
+------------------------------------------+
| [ ] SPY  COMBO                 -$88.40   |
+------------------------------------------+
| 1 selected                               |   fixed bottom bar
| [⑂ Merge] [▤ Playbook] [# Tags] [🗑 Del] |   (Merge only with ≥ 2)
+------------------------------------------+

Filter bottom sheet
+------------------------------------------+
| Filters                            [ X ] |
| [ Trade 2 ] [ Time 1 ] [ Journal ] [Acct]|   tabs with active-count badge
+------------------------------------------+
| Symbol      [AAPL x] [-TSLA x] [...]     |   tab "Trade"
| Direction   [All                    v]   |
| Status      [All                    v]   |
| Result      (•) All ( ) Winners ( ) Los. |
| Asset Class [EQUITY] [OPTION] [FUTURE]   |
|             [FOREX] [CRYPTO] [COMBO]     |
|                                          |
+------------------------------------------+
| [Save View] [Update] [Rename] [Delete]   |   saved-view actions
| [Clear all]             [Show results]   |
+------------------------------------------+
```

#### Scenario: Mobile list matches the reference wireframe
- **WHEN** a user opens `/dashboard/trades` on a `375×812` viewport
- **THEN** trades render as cards with the filter trigger row, list toolbar and compact pagination shown in the reference wireframe, without horizontal page overflow

#### Scenario: Desktop table is unchanged
- **WHEN** a user opens `/dashboard/trades` on a viewport `lg` or wider
- **THEN** the existing sortable table, collapsible filter panel and sticky bulk-action toolbar are rendered and no trade cards are visible

### Requirement: Trades render as tappable cards on mobile
Below `lg`, each trade SHALL render as a `TradeCard` containing:
1. Row 1: symbol (with corporate-action split icon if applicable), direction badge (hidden for combo trades), asset class or `COMBO`, an `Open` badge for open trades, and the P&L right-aligned and colored by sign (`—` if null).
2. Row 2: `<quantity> @ <entry price> → <exit price>` (`—` for a missing exit price). For an option spread with `combo_units` the line is `<combo_units> @ <net entry> → <net exit>`, in the format of the desktop list.
3. Row 3: `<opened date> → <closed date> · <account name>`.
4. Row 4 (only if tags exist or quick notes are enabled): taxonomy badges and, if `enable_quick_notes` is enabled, the notes-count badge.

Tapping the card (outside of the notes badge) SHALL navigate to `/dashboard/trades/[id]`. Tapping the notes badge SHALL toggle the Quick Note input below the card without navigating. The card SHALL be keyboard-focusable as a link and expose the symbol as its accessible name. The empty state (`No trades found…`), loading spinner and error/retry state SHALL be the same as for the table.

#### Scenario: Tap opens trade detail
- **WHEN** the user taps a trade card outside the notes badge
- **THEN** the router navigates to `/dashboard/trades/<trade id>`

#### Scenario: Notes badge opens quick note input
- **WHEN** quick notes are enabled and the user taps the notes badge on a card
- **THEN** the Quick Note input opens below that card and no navigation happens

#### Scenario: Combo trade card hides direction
- **WHEN** a combo trade is rendered as a card
- **THEN** no LONG/SHORT badge is shown and `COMBO` is displayed as asset class

#### Scenario: Open spread on a card
- **WHEN** a card shows an open spread with `combo_units` 2 and `net_entry_price` 0.33
- **THEN** its price line reads `2 @ $0.33 Cr → —`

#### Scenario: Covered call on a card
- **WHEN** a card shows a combo of shares and options
- **THEN** its price line shows "—" for quantity, entry and exit
