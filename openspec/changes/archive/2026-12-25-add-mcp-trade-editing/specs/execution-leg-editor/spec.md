## ADDED Requirements

### Requirement: Editing a leg keeps an open spread open
When a leg of an open combo trade is edited, the system SHALL keep the trade open and without P&L as long as one of its contracts is still open.

#### Scenario: Commission corrected on an open spread
- **WHEN** the user or an agent changes the commission of a leg of an open spread
- **THEN** `closed_at`, `pnl` and `net_pnl` SHALL stay empty

#### Scenario: Partly closed spread
- **WHEN** a leg of an open spread is changed of which one of two units is already closed
- **THEN** `closed_at`, `pnl` and `net_pnl` SHALL stay empty
