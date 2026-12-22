# scheduled-broker-sync Specification

## Purpose
Import trades automatically at a time and on weekdays the user chooses per broker account, and show the result of the last run.
## Requirements
### Requirement: Automatic sync is configured per account
The user SHALL be able to switch an automatic sync on or off per account and to set its time, weekdays and lookback (1 to 30 days). It SHALL be off by default, with 07:00, Monday to Friday and 7 days preselected, in the user's time zone. Accounts whose broker does not support it SHALL be rejected with HTTP 422.

#### Scenario: New account
- **WHEN** an account is created
- **THEN** its automatic sync SHALL be off

#### Scenario: Advanced options
- **WHEN** the user opens the automatic sync settings
- **THEN** switch, time and weekdays SHALL be visible and the lookback SHALL be under collapsed advanced options

#### Scenario: Pausing one account
- **GIVEN** automatic sync is on for an IBKR and a Schwab account
- **WHEN** the user switches it off for the IBKR account
- **THEN** it SHALL be saved without a connection test, no scheduled runs or new errors SHALL occur for that account, its time, weekdays and lookback SHALL be kept, manual sync SHALL still work, and the Schwab account SHALL be unaffected

#### Scenario: Connection fails when switching on
- **WHEN** the user switches the sync on and the connection test fails
- **THEN** the reason SHALL be shown and the sync SHALL stay off

### Requirement: The sync runs once per selected day
The backend SHALL start the sync once on each selected weekday at the set local time, without an external scheduler. A start missed by less than 60 minutes SHALL be made up.

#### Scenario: Monday to Friday at 07:00
- **WHEN** it is 07:00 on a Tuesday in the configured time zone
- **THEN** exactly one run SHALL start, even with several backend workers

#### Scenario: Day not selected
- **WHEN** it is Sunday and only Monday to Friday are selected
- **THEN** no run SHALL start

#### Scenario: Clock change
- **WHEN** the configured time zone switches to or from daylight saving time
- **THEN** the run SHALL still start at the set local time, once that day

### Requirement: The run uses the existing sync without override
A scheduled run SHALL call the same account sync as the manual one, for the chosen lookback and without override. If the last successful run is longer ago, it SHALL reach back to that run, at most 365 days. Trade IDs, journal, tags, annotations, playbook links, notes and images SHALL stay unchanged.

#### Scenario: Two-day lookback after a weekend
- **GIVEN** a lookback of 2 days and a last success on Friday morning
- **WHEN** the run starts on Monday
- **THEN** it SHALL also import Friday's executions

#### Scenario: Ten days without success
- **WHEN** a run succeeds after 10 days of failed runs
- **THEN** it SHALL also import the executions of those 10 days

#### Scenario: Same data twice
- **WHEN** the same broker data is imported twice
- **THEN** the second run SHALL create no executions or trades

#### Scenario: Close arrives for a documented open trade
- **GIVEN** an open trade, single-leg or option spread, with journal, tag, annotation, playbook, note and image
- **WHEN** a run imports its closing executions
- **THEN** the same trade SHALL be closed and that metadata SHALL be unchanged

### Requirement: Failures are recorded and shown
Every scheduled and manual sync SHALL store start, end, trigger, result, counts and a readable error without credentials. The account settings page SHALL show the last success and, if it is newer, the last error. A failed run SHALL NOT be repeated automatically that day.

#### Scenario: Login expired
- **WHEN** the broker login has expired at run time
- **THEN** nothing SHALL be imported and the account SHALL show the error

#### Scenario: Run hangs
- **WHEN** a run takes longer than 10 minutes
- **THEN** it SHALL be stopped, recorded as failed and the next account SHALL run

#### Scenario: One account fails
- **WHEN** the Schwab run fails and an IBKR run is due
- **THEN** the IBKR run SHALL still import its trades

#### Scenario: Import rolls back
- **WHEN** an import fails and is rolled back
- **THEN** the failed run SHALL still be recorded

