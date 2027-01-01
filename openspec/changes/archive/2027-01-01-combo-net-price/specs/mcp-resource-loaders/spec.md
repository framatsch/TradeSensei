## MODIFIED Requirements

### Requirement: Get Trade By ID
The system SHALL provide an MCP tool `get_trade` that returns a single trade owned by the authenticated user, identified by its UUID, including core fields, `notes`, `user_rating`, `tradingview_link`, `playbook_id`, taxonomy assignments, annotation assignments, an image reference count with filenames (not binary content), and the trade's timestamped quick notes embedded inline. The result SHALL also contain `is_combo`, `combo_units`, `net_entry_price` and `net_exit_price`, with the values the REST API returns for the same trade. The tool description SHALL state that a positive net price is a credit and a negative one a debit.

#### Scenario: Load an owned trade
- **WHEN** the authenticated user calls `get_trade` with a `trade_id` that belongs to them
- **THEN** the tool returns the trade's fields, its taxonomy and annotation assignments, image reference filenames and count, and an embedded `quick_notes` array (each with id, content, emotion, created_at)

#### Scenario: Requesting another user's trade
- **WHEN** the user calls `get_trade` with a `trade_id` that does not belong to them
- **THEN** the tool returns an error indicating the trade was not found

#### Scenario: Unknown trade id
- **WHEN** the user calls `get_trade` with a `trade_id` that does not exist
- **THEN** the tool returns an error indicating the trade was not found

#### Scenario: Load an option spread
- **WHEN** the user calls `get_trade` for a spread with a net entry credit of 0.67
- **THEN** the result contains `is_combo` true, `net_entry_price` "0.67" and `entry_price` null
