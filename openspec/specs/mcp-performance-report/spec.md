# mcp-performance-report Specification

## Purpose
Gives an MCP client key figures of closed trades without access to the single trades.

## Requirements
### Requirement: Performance report
`get_performance_report` SHALL return for a portfolio, and optionally one account and a period in whole days, the key figures, the maximum drawdown, and P&L, number of trades and win rate per month, symbol and asset class. Everything SHALL be based on closed trades and on P&L after commission. For a selection in one currency the key figures SHALL equal those of the reporting page. The answer SHALL NOT contain journals, notes, legs, prices, trade ids or curves.

#### Scenario: Reports without access to trades
- **WHEN** a token with only `reports:read` requests a report and then calls `get_trade`
- **THEN** the report SHALL be returned and `get_trade` SHALL be refused

#### Scenario: Breakdown adds up
- **WHEN** a selection in one currency has a trade with P&L 2.00 and commission 3.00
- **THEN** total, month, symbol and asset class SHALL all count it as -1.00 and as a loss

#### Scenario: Several currencies
- **WHEN** the selection has trades in USD and EUR
- **THEN** money figures SHALL be given per currency, and total, profit factor and drawdown SHALL be null

#### Scenario: Limited token without an account
- **WHEN** a token limited to account A requests a report for a portfolio with the accounts A and B
- **THEN** all figures SHALL come from A only

#### Scenario: Limited token, nothing allowed
- **WHEN** the token requests a report for account B, or for a portfolio without an allowed account
- **THEN** the answer SHALL be "not found"

#### Scenario: Cached figures
- **WHEN** the reporting page showed the whole portfolio shortly before a limited token requests the report
- **THEN** the report SHALL contain only the allowed accounts, and the page SHALL still show all

#### Scenario: Foreign portfolio or wrong account
- **WHEN** the portfolio belongs to another user, or the account does not belong to the portfolio
- **THEN** the answer SHALL be "not found"

#### Scenario: No closed trades
- **WHEN** the selection has no closed trades
- **THEN** the report SHALL be returned with zero trades and no error

