# mcp-trade-editing Specification

## Purpose
TBD - created by archiving change add-mcp-trade-editing. Update Purpose after archive.
## Requirements
### Requirement: Tools for changing trades in the MCP connection
The system SHALL offer the trade editing tools in the existing MCP connection, on every transport, as tools of their own next to the documentation tools. It SHALL mark `get_trade_legs` as read-only and the other two as changing data, so that a client can ask for approval per tool.

| Tool | Input | Answer |
|---|---|---|
| `get_trade_legs` | `trade_id` | trade, `legs`, `open_contracts` (`contract`, side, quantity, average entry), `unlinked_executions`, `not_closable_reason` |
| `close_trade` | `trade_id`, `closing_trade_ids`, `prices` (list of `contract`, `price`, `commission`), `closed_at`, `confirm` | `applied`, `before`, `after`, `warnings`, `confirm` |
| `edit_trade_leg` | `leg_id`, any of `price`, `quantity`, `commission`, `executed_at`, `pnl`, and `confirm` | as above |

#### Scenario: One connection
- **WHEN** a token with the permission calls `tools/list` at `/mcp`
- **THEN** the answer SHALL contain the documentation tools and these three tools with their hints

### Requirement: Editing needs the token permission
The system SHALL list and run `close_trade` and `edit_trade_leg` only for a token with `trades:edit`, and `get_trade_legs` only for a token with `trades:read`.

#### Scenario: Token without the permission
- **WHEN** a token without `trades:edit` calls `tools/list`, or calls `close_trade` by name through `POST /mcp` or `/mcp/messages`
- **THEN** the list SHALL NOT contain `close_trade` and `edit_trade_leg`, and the call SHALL be refused, change nothing, and name the missing permission

#### Scenario: Read-only token
- **WHEN** a token with `trades:read` calls `get_trade_legs`
- **THEN** the legs SHALL be returned

### Requirement: Preview and confirmation before writing
A call without `confirm` SHALL store nothing and SHALL return the trade before and after, warnings, and a confirmation code. A call with `confirm` SHALL store the edit only if it leads to the result for which the code was issued. An edit SHALL be stored completely or not at all.

#### Scenario: Preview, then write
- **WHEN** a tool is called without `confirm` and then with the returned code
- **THEN** the first call SHALL store nothing, and the second SHALL store the result shown by the first

#### Scenario: Data changed in between
- **WHEN** an import, an edit in the web UI, or a new note on a closing trade changes the result between the two calls
- **THEN** the second call SHALL store nothing and SHALL return a new preview with a new code

#### Scenario: Error in the middle of an edit
- **WHEN** an edit with several steps fails in a later step
- **THEN** no step SHALL be stored

#### Scenario: Import at the same time
- **WHEN** an import of the account is running
- **THEN** the edit SHALL wait for it and SHALL work on the data after the import

### Requirement: Only own trades
The system SHALL treat trades, legs and closing trades of other users as not found.

#### Scenario: Trade of another user
- **WHEN** any tool is called with a trade, leg or closing trade id of another user
- **THEN** the answer SHALL be a "not found" error and nothing SHALL change

### Requirement: Show legs and open contracts
`get_trade_legs` SHALL return the active legs with their ids, per contract the quantity that is still open, and executions of the same account and contracts that belong to no trade. If `close_trade` would refuse the trade, `not_closable_reason` SHALL state why.

#### Scenario: Open put spread
- **WHEN** the tool is called for an open spread, short 500 put and long 495 put
- **THEN** it SHALL return two legs and two open contracts, one short and one long

#### Scenario: Ratio spread
- **WHEN** one contract of a spread has one short and the other two long, and one of the long ones was sold
- **THEN** the open quantity SHALL be one for each contract

### Requirement: Close a trade with a leg left open
`close_trade` SHALL first take in the trades given in `closing_trade_ids` and then add a manual closing leg for every contract that is still open, at the price given for it. The trade SHALL keep its id and documentation. `closed_at` SHALL be required when a price is given, and SHALL lie between the opening of the trade and now, and not before the opening of a contract it closes.

The scenarios use an invented SPY put spread: short 500 put at 5.00 and long 495 put at 3.00, one contract each, commission 0.65 per leg. `net_pnl` is `pnl` minus the commission of all legs.

#### Scenario: Short leg bought back, long leg worthless
- **GIVEN** the buyback at 2.00 was imported as a separate trade (broker P&L 298.70, commission 0.65)
- **WHEN** `close_trade` is applied with that trade in `closing_trade_ids` and price 0 for the 495 put
- **THEN** exactly one SPY trade SHALL exist, closed, with the id of the spread, four legs, `pnl` -1.30 and `net_pnl` -3.25
- **THEN** its journal, notes, tags, annotations, images and playbook SHALL be unchanged

#### Scenario: Both legs closed with separate orders
- **WHEN** both separate trades are given in `closing_trade_ids` and no price
- **THEN** one closed trade with four imported legs SHALL remain

#### Scenario: Closed before the buyback is imported
- **WHEN** `close_trade` is applied with price 2.00 and commission 0.65 for the 500 put and price 0 for the 495 put
- **THEN** the trade SHALL be closed with four legs, `pnl` 0 and `net_pnl` -1.95

#### Scenario: Later imports do not reopen or change it
- **GIVEN** a trade closed as in one of the scenarios above
- **WHEN** imports bring an unrelated execution, the missing buyback, the expiry or a sale of the long leg, and another unrelated execution, with and without overwrite
- **THEN** the trade, its legs and its P&L SHALL be unchanged after each import and no further SPY trade SHALL exist

#### Scenario: Another trade holds the same contract
- **GIVEN** a second open trade that holds the 495 put
- **WHEN** the spread is closed, and an import then brings the sale of one 495 put
- **THEN** the preview SHALL have named the second trade, the second trade SHALL be closed by the import, and the spread SHALL be unchanged

#### Scenario: Closing trade opened in the same second
- **WHEN** spread and closing trade have the same opening time
- **THEN** the spread SHALL be the trade that remains

#### Scenario: Partly closed contract
- **GIVEN** a spread that bought two 495 puts at 3.00 and one at 3.60, of which one was sold
- **WHEN** the remaining two are closed at 0
- **THEN** the P&L of the manual leg SHALL be -660

#### Scenario: Prices do not match the open contracts
- **WHEN** a price is missing for an open contract, or given for a contract that is not open
- **THEN** the call SHALL be refused, naming the open contracts

#### Scenario: Closing trade does not fit
- **WHEN** the closing trades hold an opening leg, a leg without opening/closing marker, a share of a divided execution, another contract, the same direction, together more than the open quantity, or for a spread a leg without a broker P&L
- **THEN** the call SHALL be refused, stating the reason

#### Scenario: Closing trade with documentation
- **WHEN** a closing trade has notes, images, annotations, a playbook, a rating, a chart link, a stop loss or a take profit
- **THEN** the preview SHALL list what will be lost

#### Scenario: Marked as closed with an open contract
- **GIVEN** a spread that was merged with the buyback in the web UI and counts as closed with three legs
- **WHEN** `close_trade` is applied with price 0 for the 495 put
- **THEN** the trade SHALL have four legs and `pnl` -1.30

#### Scenario: Trade that cannot be closed
- **WHEN** no contract is open, a leg of a spread cannot be assigned to a contract, a closing leg of the spread is a share of a divided execution, or a contract had a corporate action while it was held
- **THEN** the call SHALL be refused, stating the reason

#### Scenario: Trade with a single contract
- **WHEN** `close_trade` is applied to an open stock or option trade, with or without a `conid`
- **THEN** the trade SHALL be closed with its P&L and SHALL be unchanged after a later import

### Requirement: Correct a leg
`edit_trade_leg` SHALL change price, quantity, commission, time or P&L of one leg, recompute the trade, and protect it from being overwritten by later imports. Commission SHALL NOT be negative.

An edit SHALL be refused if afterwards more is closed than opened, or a contract is closed before it was opened. An edit that reduces such a flaw in existing data SHALL be allowed.

#### Scenario: Closing price of a stock trade
- **WHEN** the closing price of an imported stock trade is changed and an import follows
- **THEN** the trade SHALL show the P&L of the new price before and after the import

#### Scenario: Worthless leg was sold after all
- **GIVEN** a spread that was closed with price 0 for the 495 put
- **WHEN** the price of that leg is changed to 0.05
- **THEN** the P&L of the trade SHALL rise by 5.00

#### Scenario: Leg of an open spread
- **WHEN** a leg of an open spread is changed
- **THEN** the spread SHALL stay open, and a later import of its closing order SHALL close it

#### Scenario: P&L that would have no effect
- **WHEN** `pnl` is given for a trade that is not a spread
- **THEN** the call SHALL be refused, because its P&L is computed from prices

#### Scenario: Opening leg of a contract that was already closed
- **WHEN** price or quantity of an opening leg of a spread is changed and its contract has closing legs
- **THEN** the preview SHALL warn that the P&L does not change

#### Scenario: Leg that cannot be edited
- **WHEN** the leg is deleted, belongs to no trade, is a share of a divided execution, or belongs to a spread with such a share as closing leg or with a leg that cannot be assigned to a contract
- **THEN** the call SHALL be refused and nothing SHALL change

### Requirement: Audit of applied edits
Every applied edit SHALL write one audit event of its own with user, trade and token id, in addition to the general entry of the request. It SHALL NOT contain prices, quantities or P&L. Previews and refused edits SHALL NOT write one.

#### Scenario: Previewed and applied close
- **WHEN** `close_trade` is previewed and then applied
- **THEN** exactly one `trade.closed` event SHALL exist

