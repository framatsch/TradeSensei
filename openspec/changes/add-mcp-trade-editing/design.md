## Context

`app/api/mcp.py` has one tool list, served by `POST /mcp` and by the legacy SSE pair `/mcp/sse` and `/mcp/messages`. A valid token may use every tool. The trade logic lives in `TradeService` and `ExecutionService`.

The behaviour below was checked on `d38d70d` with throwaway tests that ran the real import against a test database.

| Case | Result today |
|---|---|
| Spread open, short leg bought back, both merged, long leg booked out at 0 | Closed. Unchanged after a later import, the expiry of the long leg, a real sale of it, and an import with overwrite |
| Same, then "fresh start" import | Everything is deleted and built from the file, the manual closing is gone |
| Spread closed by hand before the buyback is imported | Stays closed. Buyback and expiry stay without a trade, one warning each |
| Another trade with the same long contract, then sale or expiry | The other trade is closed correctly, the hand-closed spread does not change |
| Second spread with the same contracts, closed by one order | Closed correctly |
| Second spread with the same contracts, only the short leg bought back | The buyback gets no separate trade, it stays without a trade |
| Spread merged with the buyback but still open | The next import splits it up again |
| Leg of an open spread edited | Spread is marked as closed |
| `partial_close_trade`, 40 of 100 imported shares | Closed part has no legs and no P&L. After the next import 100 are open again, so 140 shares are shown |

The spec was reviewed by Antigravity against the code. Every finding was checked before it was adopted.

## Goals / Non-Goals

**Goals:**
- The agent can close a trade and correct its legs, and the result survives later imports.
- The user can refuse this without losing the documentation tools.

**Non-Goals:**
- Any change to import, aggregator or broker adapters.
- Deleting trades or legs. Decided separately by the user.
- Partial close. The existing function gives wrong results, see above, and has to be repaired first, as its own change.
- A general merge tool. A merge deletes trades and part of their documentation and cannot be undone in one step. Spreads whose legs were closed separately are covered by `close_trade`.
- Stop loss, take profit, symbol, direction, creating trades.

## Decisions

### D1: Own endpoint plus token permission

The new endpoint has its own tool list. `_dispatch_jsonrpc` gets the tool list as a parameter. Because the lists are separate, the existing transports answer "Unknown tool" for editing tools, whatever the token may do. The new endpoint has no legacy SSE variant.

The token gets a column `can_edit_trades`, `false` by default. The new endpoint checks it before reading the message and answers 403. It is set when a token is created and cannot be changed later; creating tokens needs a login in the web UI, not a token. The guide recommends a separate token for the new connector, so that revoking it leaves journaling untouched.

*Alternatives:* a filter inside the one endpoint cannot be refused as a connector. A server-wide switch would be a third place to configure the same thing.

### D2: `close_trade` books out what is still open

A trade is not just flagged as closed. The open quantity per contract is computed from the legs, and the agent states a closing price for each open contract, 0 for a worthless one. The tool adds one manual closing leg per contract. The trade is then really balanced, so P&L is complete and the existing import protection applies.

**Contract key.** `conid` if present, else symbol, expiry, type and strike. A trade with a single contract needs neither. A spread with a leg that has neither is refused.

**Manual leg.** It copies symbol, `conid`, asset class, multiplier, currency, strike, expiry and type from the opening leg of the contract and is marked as closing (`C`). `create_manual_execution` cannot do this, so the leg is created through `ExecutionRepository.create`. Its P&L is (price − entry) × quantity × multiplier, reversed for a short leg. The entry is the average of the opening quantity still open after first-in-first-out. Commission is given per contract, default 0.

**Closing trades.** `closing_trade_ids` are taken in through `TradeService.merge_trades`, which keeps the broker's price, commission and P&L. That function keeps the trade that was opened first and decides by `conid` alone whether the result is a spread. An optional `survivor_id` makes it keep the given trade and its spread flag. Without the parameter it behaves as today.

The tests showed two existing errors in the merge, which are fixed because `close_trade` depends on them: every second tag of a merged trade was lost, and taking in more than one trade could fail.

Every leg of a closing trade must be a pure closing leg of an open contract in the opposite direction. The sum over all closing trades must not exceed the open quantity. For a spread the leg must carry a broker P&L other than 0. Schwab and SnapTrade store 0 as a placeholder, which would make the P&L of the spread wrong. In that case the agent states prices instead.

The tool also works on a trade that is marked as closed while a contract is still open. This is the state after a merge of the first leg in the web UI.

*Alternative:* a "closed anyway" flag. It would leave a wrong P&L and need new rules in the import.

### D3: Preview, confirmation code, all or nothing

`TradeEditService` runs each edit in `session.begin_nested()` on the request session. For a preview or an error the savepoint is rolled back. This was tried out for preview, error and apply. It requires that nothing inside commits. `merge_trades`, `ExecutionRepository.create` and `_re_aggregate_trade` only flush. `update_execution` commits, so its part before the commit moves into a method that both callers use.

A preview returns `confirm`, a hash of its own result (before, after, warnings, without ids of new legs). To write, the agent repeats the call with that code. The server runs the edit again, compares the hash and rolls back on a difference, then returns the new preview. This covers imports, edits in the web UI and added notes with one check, and it makes a write without a preview impossible.

Each edit first reads only the account id, locks the account (`AccountRepository.lock_by_id`) as the import does, and loads trade and legs after that. Trades without an account are not touched by imports and need no lock.

The analytics cache is invalidated after an applied edit only.

*Alternative:* a flag `apply=true`. It allows writing without a preview and does not notice changed data.

### D4: Every edit protects the trade

`TradeEditService` calls `mark_manually_edited` for every applied edit. The reused functions do not do this for leg edits. Later imports then leave a closed trade alone and can still close an open one.

### D5: P&L after editing a leg

The P&L of a spread is the sum of the values stored on its closing legs. The P&L of other trades is computed from prices, a stored value is ignored. Therefore:

- When price or quantity of a closing leg of a spread changes, its P&L is recomputed as in D2, unless the call states one.
- `pnl` is refused for trades that are not spreads.
- When price or quantity of an opening leg changes and the contract already has closing legs, the answer warns that their P&L did not change.

### D6: Refusals

- Shares of an execution that was divided between trades cannot be edited. A spread that holds such a share as closing leg can be neither closed nor edited, because recomputing it loses or doubles P&L.
- A contract with a corporate action during the holding period cannot be closed, because its stored and current quantities differ.
- Deleted legs and legs without a trade are treated as not found.

### D7: Fix for open spreads in `update_execution`

`_re_aggregate_trade` treats every spread as closed. Merge relies on that, so the shared function stays as it is. If the spread was open before and still has an open contract, `update_execution` clears `closed_at`, `pnl` and `net_pnl` again. This is the state the import produces for an open spread.

### D8: Audit

Applied edits write `trade.closed` or `execution.updated` with user, trade and token ids. No prices, quantities or P&L, as required by the audit policy. The route is excluded from the automatic audit entry for POST requests, as other routes with their own entry are. For this the token check returns the token, not only the user.

## Risks / Trade-offs

- [The long leg expires or is sold later] → The import reports one warning and the trade shows the note about an unlinked execution. Trade and P&L stay as they are. After a real sale the agent can correct the price of the manual leg.
- [Another open trade holds the same contract] → Imports still close it correctly. If its legs are closed separately, their fills stay without a trade. `get_trade_legs` therefore lists executions without a trade for the contracts of the trade, so that the agent can state price and commission from them. `close_trade` names the other trades in its warnings.
- [One order bought back the short legs of several spreads] → The user confirmed that this does not happen, because they always close per spread. It stays a documented limit. The buyback does not fit into one spread and is refused. The agent closes each spread with stated prices. The separate buyback trade then disappears with the next import that contains a new execution, until then its P&L counts twice. If the buyback trade is documented it does not disappear, and the user has to delete it in the web UI. The answer says so.
- ["Fresh start" import] → Deletes manual closings like all other data of the account. This is its purpose. The guide mentions it.
- [`pnl` mixes conventions] → IBKR reports P&L after commission, the manual leg stores it before commission, and `net_pnl` subtracts commissions from both. The double deduction for IBKR legs exists today and is not changed here.
- [Closing trade carries its own documentation] → Journal and tags are kept, the rest is lost, as with every merge. The preview lists it.
- [No undo] → The manual leg can be removed in the web UI. Taking in a closing trade cannot be undone in one step.
- [`verify-manual-combo-leg-close` pins the web UI repair] → Not affected, merge and manual legs behave as before.

## Migration Plan

One additive migration. Rollback is the downgrade plus reverting the code. Trades edited before a rollback stay valid.
