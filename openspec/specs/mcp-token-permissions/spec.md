# mcp-token-permissions Specification

## Purpose
Limits what an MCP token may do and which accounts it reaches. "Design D1" below is the table in `openspec/changes/archive/2026-12-26-add-mcp-token-permissions/design.md`.

## Requirements
### Requirement: Tools need a permission
The MCP connection SHALL list and run a tool only if the token has the permission assigned to it in the table of design D1, on every transport. `list_accounts`, `list_portfolios`, `get_metadata_schema`, `get_taxonomy` and `get_annotation_definition` SHALL be available to every token. Every other tool SHALL have exactly one permission.

#### Scenario: Reports only
- **WHEN** a token has only `reports:read` and calls `tools/list`
- **THEN** the list SHALL contain `get_performance_report` and the five tools for every token, and nothing else

#### Scenario: Tool without permission
- **WHEN** a token without `playbooks:write` calls `update_strategy_playbook` by name
- **THEN** nothing SHALL change, and the error SHALL name the missing permission and the settings page

#### Scenario: Permission withdrawn
- **WHEN** the user removes a permission while the agent is connected
- **THEN** the next call that needs it SHALL be refused

### Requirement: Limit to accounts
A token limited to accounts SHALL see and change only trades and legs of these accounts, and `list_accounts` and `list_portfolios` SHALL show only these accounts and their portfolios. Anything outside the limit, including trades without an account, SHALL be treated as not found. Check-ins, playbooks, tags and annotation definitions SHALL NOT be limited.

#### Scenario: Search
- **WHEN** a token limited to account A searches trades of a user with trades in A and B
- **THEN** results and total SHALL contain only trades of A

#### Scenario: Known id outside the limit
- **WHEN** the token calls any tool with the id of a trade, or of a note on a trade, in B
- **THEN** the answer SHALL be the same as for an id that does not exist, and nothing SHALL change

#### Scenario: Same result with and without a limit
- **WHEN** a trade of an allowed account is closed or corrected, once with a limited and once with an unlimited token, from the same starting point
- **THEN** preview, stored trade and its markers SHALL be the same

#### Scenario: Leg without an account
- **WHEN** a trade of an allowed account has a leg that has no account itself
- **THEN** `get_trade_legs` and the previews of `close_trade` and `edit_trade_leg` SHALL be the same as for a token without a limit

#### Scenario: Leg of an allowed account in a trade outside the limit
- **WHEN** `edit_trade_leg` is called with this leg
- **THEN** the leg SHALL be not found, and the trade SHALL NOT change

#### Scenario: Deleted account
- **WHEN** the only account of the limit is deleted
- **THEN** the token SHALL see no trades

### Requirement: Older versions refuse new tokens
A token that was created or edited by this version SHALL NOT be accepted by version 1.28.1, because that version does not know its limits.

#### Scenario: Request reaches the old version
- **WHEN** a token limited to "reports only" is used on 1.28.1 during the rollout or after a rollback
- **THEN** the answer SHALL be 401

#### Scenario: Token created through the old version
- **WHEN** the request to create a limited token reaches 1.28.1 during the rollout
- **THEN** it SHALL fail and no token SHALL be stored

#### Scenario: Token that was never edited
- **WHEN** a token from before the update is used on 1.28.1 or on the new version
- **THEN** it SHALL work on both

### Requirement: No numbers of other accounts in refusals
When `update_taxonomy` refuses to narrow a tag in use, the MCP answer SHALL state the reason without the number of assignments.

#### Scenario: Tag used in another account
- **WHEN** a limited token removes "trades" from the scope of a tag that only trades of another account use
- **THEN** the call SHALL be refused without a number

### Requirement: Hints for the client
Every tool in `tools/list` SHALL state whether it only reads or changes data, as in the table of design D7.

#### Scenario: Reading and changing tool
- **WHEN** a client lists the tools
- **THEN** `get_trade` SHALL have `readOnlyHint: true` and `update_trade_journal` SHALL have `readOnlyHint: false`

### Requirement: A stream belongs to one token
On the legacy transport, a stream SHALL deliver answers only for the token that opened it.

#### Scenario: Another token of the same user
- **WHEN** a second token of the user posts to the session of the first, or opens a stream with the id of a session in use
- **THEN** the post SHALL be refused with 403 and the opening with 400, and the first stream SHALL stay open and unchanged

