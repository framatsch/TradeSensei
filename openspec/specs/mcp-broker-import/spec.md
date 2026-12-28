# mcp-broker-import Specification

## Purpose
Lets an MCP client start the broker import of one account and read its import state.

## Requirements
### Requirement: Start a broker import
`import_from_broker` SHALL import one account through the existing sync and import pipeline, for a period of 1 to 365 days, 30 by default. It SHALL return the number of new and skipped trades, and all warnings, without a list of the trades. It SHALL NOT overwrite edited trades and SHALL NOT offer to do so. The result SHALL be stored before the answer is sent.

#### Scenario: IBKR account with Flex access
- **WHEN** a token with `import:run` calls the tool for this account
- **THEN** new trades SHALL be imported once, and the run SHALL appear in the import history as a manual run

#### Scenario: Account without automatic import
- **WHEN** the account is inactive, a manual one, or has no broker access stored
- **THEN** the call SHALL be refused with the reason, and neither the broker SHALL be contacted nor a run be recorded

#### Scenario: Account outside the limit
- **WHEN** the token is limited to other accounts
- **THEN** the account SHALL be treated as not found and the broker SHALL NOT be contacted

#### Scenario: Duplicate in an account outside the limit
- **WHEN** the token is limited and the import contains a transaction that is already stored
- **THEN** the result SHALL be the same as for an import started in the web UI

#### Scenario: Import already running
- **WHEN** a manual or scheduled run of the account that started less than 10 minutes ago has not finished
- **THEN** the call SHALL be refused and SHALL NOT contact the broker

#### Scenario: Two calls at the same time
- **WHEN** a second call for the same account arrives at once, while the broker is being asked, or while trades are being stored
- **THEN** it SHALL be refused without waiting, and the broker SHALL be contacted once

#### Scenario: Broker fails
- **WHEN** the broker is unavailable or refuses the access
- **THEN** the answer SHALL state the same reason as the stored run, without any secret or address, and the run SHALL be stored as failed

#### Scenario: Audit
- **WHEN** a started import ends
- **THEN** one audit entry SHALL name account, token, outcome and counts

### Requirement: Import state of an account
For a token with `import:run`, `list_accounts` SHALL return for each account `can_import` and `last_import` as defined in design D5. For any other token it SHALL return neither.

#### Scenario: Token without the import permission
- **WHEN** a token with only `playbooks:read` calls `list_accounts`
- **THEN** the answer SHALL NOT say whether broker access is stored or when an import ran

#### Scenario: Server restarted during an import
- **WHEN** a run is still `running` more than 10 minutes after its start
- **THEN** `last_import` SHALL show it as `interrupted`, and a new import SHALL be possible

#### Scenario: Client gave up waiting
- **WHEN** the client stopped waiting and the import finished later
- **THEN** `last_import` SHALL show the outcome

