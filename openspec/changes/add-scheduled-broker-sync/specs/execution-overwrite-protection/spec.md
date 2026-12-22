## ADDED Requirements

### Requirement: Every way of adding metadata protects the trade
The system SHALL mark a trade as manually edited whenever a journal, tag, annotation, note, image or playbook is added, including through the MCP tool `sync_trade_metadata`, bulk tagging, tag-only updates and metadata copied to trades of the same position. Trades that already have such metadata SHALL be marked once by the migration.

#### Scenario: Import after MCP documentation
- **GIVEN** a trade documented only through `sync_trade_metadata`
- **WHEN** an import without override rebuilds the account's trades
- **THEN** the trade SHALL keep its ID, journal, tags and annotations

#### Scenario: Import after bulk tagging
- **GIVEN** a trade whose only metadata is a tag set by bulk tagging
- **WHEN** an import adds an earlier execution of the same contract
- **THEN** the trade SHALL keep its ID and tag

#### Scenario: Trades documented before this change
- **WHEN** the migration has run
- **THEN** every trade with existing metadata SHALL be protected
