## MODIFIED Requirements

### Requirement: Ground-Truth Generator Script
The system SHALL provide a `flex_query_aggregation.py` script to parse IBKR XML flex queries and generate the ground-truth database PnL, factoring in commissions, `TransactionTax`, and `CashTransaction` items (FEE category).

#### Scenario: Running the ground-truth generator
- **WHEN** the script is executed against historical XML files
- **THEN** it SHALL use the one of `ibCommission` and `commission` with the larger absolute value, count a positive value as a credit, and subtract taxes and fees from the net performance.
