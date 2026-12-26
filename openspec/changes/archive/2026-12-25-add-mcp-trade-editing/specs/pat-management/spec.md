## ADDED Requirements

### Requirement: Trade editing permission
Each token SHALL have a permission to change trades, `can_edit_trades`, that is off unless it is requested when the token is created. It SHALL NOT be changeable afterwards. Tokens that existed before SHALL NOT have it. The token list in the API and in the settings SHALL show it.

#### Scenario: Default
- **WHEN** a token is created without stating the permission, or existed before the update
- **THEN** `can_edit_trades` SHALL be `false`

#### Scenario: Create a token with the permission in the settings
- **WHEN** the user ticks "Allow changing trades", which is not ticked by default, and generates the token
- **THEN** the token SHALL have the permission and the token list SHALL show it
