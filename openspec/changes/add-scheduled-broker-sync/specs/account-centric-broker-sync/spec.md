## ADDED Requirements

### Requirement: One import per account at a time
The system SHALL NOT write two imports for the same account at the same time, regardless of trigger or backend worker. A later import SHALL wait for the running one.

#### Scenario: Manual and scheduled sync together
- **WHEN** both start for the same account at the same time
- **THEN** they SHALL import one after the other and create no duplicates

### Requirement: IBKR sync requests the needed number of days
The IBKR sync SHALL request the report as a number of past days, at most 365, and SHALL NOT send a date as the period.

#### Scenario: Seven-day lookback
- **WHEN** a sync for the last 7 days runs
- **THEN** the Flex request SHALL ask for 7 days

### Requirement: IBKR polling waits for a report in progress
The IBKR sync SHALL keep polling while IBKR reports code 1019 and SHALL stay within 10 requests per minute.

#### Scenario: Report in progress
- **WHEN** the first poll returns 1019 and the second returns the report
- **THEN** the sync SHALL import the report

### Requirement: Sync errors contain no credentials
Errors, logs, stored runs and API responses of a sync SHALL NOT contain tokens, keys or URLs with credentials.

#### Scenario: HTTP error from IBKR
- **WHEN** IBKR answers with HTTP 403
- **THEN** the error SHALL name the status code and SHALL NOT contain the Flex token
