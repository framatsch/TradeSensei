## ADDED Requirements

### Requirement: Adapters declare support for scheduled sync
Each broker adapter SHALL declare whether its remote sync can run on a schedule. The default SHALL be no. The scheduler SHALL rely only on this declaration and SHALL NOT branch on a broker.

#### Scenario: Existing brokers
- **WHEN** the registry is inspected
- **THEN** `ibkr`, `schwab` and `snaptrade` SHALL support scheduled sync and `generic` SHALL NOT
