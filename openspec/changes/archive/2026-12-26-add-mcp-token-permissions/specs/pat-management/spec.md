## ADDED Requirements

### Requirement: Permissions and accounts of a token
Each token SHALL have a set of permissions and optionally a limit to accounts of the user. Creating or editing SHALL be refused with 422 for `null` as name or permissions, an unknown permission, an empty set, a changing permission without the reading permission of its area, an empty account list, or a newly added account that does not belong to the user. Duplicates SHALL be stored once. The token list SHALL show permissions and accounts.

#### Scenario: Created without stating permissions
- **WHEN** a token is created through the API without permissions
- **THEN** it SHALL have the permissions of the preset "Read only"

#### Scenario: Changing without reading
- **WHEN** a token is requested with `trades:edit` but without `trades:read`
- **THEN** the API SHALL answer 422 and create no token

#### Scenario: Existing tokens after the update
- **WHEN** the update is installed
- **THEN** every token SHALL keep its tools for the same accounts and gain only `get_trade_legs`, which reads

### Requirement: Edit a token
The user SHALL be able to change name, permissions and accounts of an active token, in the API and in the settings. The token value and the expiry SHALL stay the same, and the change SHALL apply from the next request. Fields that are not sent SHALL stay unchanged. Editing SHALL need the login of the web UI and SHALL write an audit entry.

#### Scenario: Rename a limited token
- **WHEN** only the name of a token limited to account A is sent
- **THEN** permissions and limit SHALL stay the same

#### Scenario: Edited several times
- **WHEN** a token is created or edited and later edited again
- **THEN** the agent SHALL still be able to sign in with it

#### Scenario: Limited token whose account was deleted
- **WHEN** the user renames it or removes a permission, and leaves the deleted account in the list
- **THEN** the change SHALL be stored, and the token SHALL still see no trades

#### Scenario: Revoked while editing
- **WHEN** a token is revoked and edited at the same time
- **THEN** it SHALL be revoked in the end, and an edit after the revocation SHALL be refused

#### Scenario: Allow changing trades for an existing token
- **WHEN** the user adds "Change trades" to a token that an agent already uses
- **THEN** the agent SHALL be able to close a trade with the same token

#### Scenario: Agent tries to extend its rights
- **WHEN** the edit endpoint is called with an MCP token
- **THEN** the API SHALL answer 401 and change nothing

#### Scenario: Token that cannot be edited
- **WHEN** the token is revoked, expired, or belongs to another user
- **THEN** the API SHALL answer 409 for a revoked or expired one and 404 for that of another user

### Requirement: Token dialog with presets
The settings SHALL use one dialog to create and to edit a token. It SHALL offer the presets below, single permissions grouped by area, and the choice between all and selected accounts. Changing a single permission SHALL switch the preset to "Custom". The dialog SHALL state that an account limit does not cover check-ins, playbooks and tags.

| Preset | Permissions |
|---|---|
| Read only (default) | `trades:read`, `checkins:read`, `playbooks:read`, `reports:read` |
| Reports only | `reports:read` |
| Document trades | Read only, plus `trades:document`, `checkins:write`, `playbooks:write`, `tags:write` |
| Document and change trades | Document trades, plus `trades:edit` |

`import:run` SHALL NOT be part of a preset.

#### Scenario: Preset and own choice
- **WHEN** the user picks "Reports only" and ticks "Start broker import"
- **THEN** the dialog SHALL show "Custom", and the token SHALL have `reports:read` and `import:run`

#### Scenario: Changing permission ticked
- **WHEN** the user ticks "Change trades"
- **THEN** "Read trades" SHALL be ticked as well, and unticking "Read trades" SHALL untick "Change trades" and "Document trades"

## REMOVED Requirements

### Requirement: Trade editing permission
**Reason**: Replaced by the permission `trades:edit`, which can also be changed later.
**Migration**: Tokens with `can_edit_trades` get `trades:edit` in the migration.
