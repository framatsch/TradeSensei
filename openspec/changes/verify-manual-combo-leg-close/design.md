## Context

The import only recognises a combo close when both legs come in one order. Legs closed separately become single trades with the placeholder entry price 0.001, and the spread stays open. This was left out on purpose in `2026-08-15-protected-trade-rebuild-isolation`, which made the manual merge durable instead.

The problem occurs only in the IBKR paper account. The user decided to keep import and trade building untouched and to accept some manual work.

All numbers in the spec were checked on v1.27.0 with throwaway tests that ran the complete import against a test database.

## Goals / Non-Goals

**Goals:**
- Pin the manual repair with tests on unchanged code.

**Non-Goals:**
- Any change to application code. If a test shows a fault, it is reported, not fixed here.
- New behaviour, UI tests, or other brokers.
- Two spreads that share a contract and one closing order. There, a closed documented trade can lose its part of the closing execution on the next import (found while preparing `close-combo-legs-individually`).

## Decisions

### D1. Integration tests through the real services

The tests use `ImportService`, `TradeService.merge_trades` and `ExecutionService.create_manual_execution` against the test database. The risk lies in how these work together, which unit tests with mocks would not show. They reuse the opening XML and the metadata helpers of `tests/integration/test_open_protected_trade_close.py`.

### D2. The later import must contain a new execution

Importing the same file again inserts nothing and ends before the rebuild, so it would prove nothing about stability. Each follow-up import therefore adds one unrelated opening execution on another symbol.

### D3. Describe today's behaviour, including its weak spots

The spec delta exists because OpenSpec requires one. It records what the code does now:

- In way B the trade counts as closed right after the merge, although the long leg is still open.
- A manual leg without a P&L value does not change the result. The form (`AddExecutionModal.tsx`) even says "leave blank to auto-compute", which is not true for combos. For the user this means: always fill in the P&L field. Correcting the label is not part of this change.
- After way B the note about an unlinked execution stays on the trade.
- `net_pnl` subtracts the commission from the P&L reported by the broker. IBKR's value is already net, so real trades have the commission deducted twice. This known fault is not judged here. If it is fixed later, the expected `net_pnl` values change on purpose.

## Risks / Trade-offs

- [The tests pass from the start and could check nothing] → For each way, change one expected value once and see the test fail.
- [`close-combo-legs-individually` is implemented later] → The import then closes the spread itself and these tests must be adapted.
