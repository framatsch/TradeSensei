## ADDED Requirements

### Requirement: A spread closed leg by leg can be repaired by hand

The system SHALL let the user turn a combo trade and the single trades that an import built
from its separately closed legs into one closed combo trade, by merging them and, if a
closing leg is still missing, adding it manually. The combo trade SHALL keep its id and its
user-supplied metadata. Later imports SHALL NOT change the repaired trade or its linked
executions.

All scenarios start with the same invented, documented SPY put spread, opened as one order
on 2026-08-01: short 500 put at 5.00 and long 495 put at 3.00, one contract each, commission
0.65 per leg. It has a journal, note, tag, annotation, image and playbook. P&L values are the
ones reported by the broker or entered by the user. `net_pnl` is `pnl` minus the commission
of all linked legs.

"A later import" means an import that contains at least one new, unrelated execution, so that
the account's trades are really rebuilt. Importing only known executions does not rebuild
anything.

#### Scenario: State after legs were closed separately
- **WHEN** an import brings the buyback of the 500 put at 2.00 (reported P&L 298) as its own order
- **THEN** the spread SHALL remain open with its two opening legs
- **THEN** one single trade with `entry_price = 0.001` and `pnl` 298 SHALL exist for the closing leg

#### Scenario: Way A - short leg bought back, long leg expired, then merged
- **GIVEN** the 500 put was bought back at 2.00 on 2026-08-10 (P&L 298, commission 0.65)
- **GIVEN** the 495 put expired on 2026-08-18: price 0, marker `C`, empty order id, P&L -301, commission 0
- **WHEN** both are imported and the user merges the spread with the two single trades
- **THEN** exactly one SPY trade SHALL exist, with the id of the spread, `is_combo=true` and four legs
- **THEN** it SHALL be closed on 2026-08-18 with `pnl` -3.00 and `net_pnl` -4.95
- **THEN** all its metadata SHALL be unchanged
- **WHEN** a later import runs
- **THEN** the trade and its four legs SHALL be unchanged and no further SPY trade SHALL exist

#### Scenario: Way B - merged after the first leg, second leg added by hand
- **GIVEN** the 500 put was bought back at 2.00 on 2026-08-10 (P&L 298, commission 0.65) and imported
- **WHEN** the user merges the spread with the single trade
- **THEN** the trade SHALL already count as closed, with three legs, `pnl` 298.00 and `net_pnl` 296.05
- **WHEN** the user adds a manual closing leg for the long put on 2026-08-10: sell one at 0.01, commission 0, P&L -300
- **THEN** the trade SHALL be closed with four legs, `pnl` -2.00 and `net_pnl` -3.95
- **THEN** all its metadata SHALL be unchanged

#### Scenario: Way B - the expiry arrives later
- **GIVEN** the repaired trade of the previous scenario
- **WHEN** an import brings the expiry of the 495 put (price 0, marker `C`, empty order id, P&L -301)
- **THEN** the import SHALL report exactly one warning, and it SHALL start with `protected_unlinked_execution`
- **THEN** the expiry execution SHALL stay without a trade and no new trade SHALL be created
- **THEN** the repaired trade SHALL keep four legs, `pnl` -2.00 and `net_pnl` -3.95, and SHALL have `has_unlinked_executions=true`
- **WHEN** a later import runs
- **THEN** it SHALL report no such warning again, and the trade, its legs and the unlinked expiry SHALL be unchanged

#### Scenario: Way B - manual leg without a P&L value
- **GIVEN** the merged trade of way B with `pnl` 298.00
- **WHEN** the user adds the manual closing leg at 0.01 without a P&L value
- **THEN** the trade SHALL have four legs and `pnl` SHALL still be 298.00, because the P&L of a combo is the sum of the values on its legs

#### Scenario: Way C - both legs closed with separate orders, then merged
- **GIVEN** the 500 put was bought back at 2.00 on 2026-08-10 (P&L 298) and the 495 put sold at 1.00 on 2026-08-11 (P&L -201), commission 0.65 each
- **WHEN** both are imported and the user merges the spread with the two single trades
- **THEN** exactly one SPY trade SHALL exist, with the id of the spread, `is_combo=true` and four legs
- **THEN** it SHALL be closed on 2026-08-11 with `pnl` 97.00 and `net_pnl` 94.40
- **THEN** all its metadata SHALL be unchanged
- **WHEN** a later import runs
- **THEN** the trade and its four legs SHALL be unchanged and no further SPY trade SHALL exist
