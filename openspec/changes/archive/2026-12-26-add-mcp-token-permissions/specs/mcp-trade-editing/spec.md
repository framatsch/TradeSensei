## MODIFIED Requirements

### Requirement: Editing needs the token permission
The system SHALL list and run `close_trade` and `edit_trade_leg` only for a token with `trades:edit`, and `get_trade_legs` only for a token with `trades:read`.

#### Scenario: Token without the permission
- **WHEN** a token without `trades:edit` calls `tools/list`, or calls `close_trade` by name through `POST /mcp` or `/mcp/messages`
- **THEN** the list SHALL NOT contain `close_trade` and `edit_trade_leg`, and the call SHALL be refused, change nothing, and name the missing permission

#### Scenario: Read-only token
- **WHEN** a token with `trades:read` calls `get_trade_legs`
- **THEN** the legs SHALL be returned
