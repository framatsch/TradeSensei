## Context

The import rebuilds the trade projection from `logical_executions`. An imported execution used by more than one trade is soft-deleted and replaced by `origin='split'` children. At the start of every rebuild `delete_split_children_for_account` removes the children and `restore_split_parents_for_account` brings the parent back.

Documented trades have `is_manually_edited = true`. Closed ones are excluded from the aggregation. Open ones take part, so that a later sale can close them. Both are resolved after the split cleanup, when their split rows are already gone.

Until v1.15.0 documenting a trade also set `user_modified = true` on its executions, which kept them out of the cleanup. That marker was removed on purpose. Bringing it back would only move the damage to the sibling trade.

Documenting through the API also documents the open siblings of the same position (`propagate_metadata_to_open_position_group`). A closed and an open documented trade that share one execution are therefore an everyday case.

The import has been hardened over months. The change has to stay small and must not touch the aggregator or the broker adapters.

### Evidence

All runs used synthetic broker files and throwaway databases. The prototype was built in a separate copy before the implementation.

| Case | v1.27.0 | Prototype |
|---|---|---|
| Shared sale or shared purchase, none documented | correct | correct |
| Two buys, one sale, one or both documented | wrong | correct |
| One buy, two sales, first, second or both documented | wrong, sibling can be deleted | correct |
| Closed part undocumented, open part documented | wrong | correct |
| Open documented trade sold in part | rest disappears | correct |
| Rest of a partial sale carries journal, playbook, rating and tags | no rest | correct |
| One buy, sales of 50, 25, 25 in separate imports | wrong | correct |
| Documented through `TradeService.update_trade` with propagation | wrong | correct |
| Two or three spreads closed by one order | wrong | correct |
| Position flip in one order, long or short part documented | wrong | correct |
| Purchase and sales in the same second | wrong | correct |
| Overwrite import | wrong | correct |
| Older purchase imported later | wrong | correct |

The existing 263 integration tests pass with the prototype, including the golden files. Six unit tests fail because they use mocked repositories or sessions and assert exact calls or a fixed query sequence.

## Goals / Non-Goals

**Goals:**

- Documented trades and their siblings keep correct legs across any number of imports.
- No quantity disappears when a documented position is sold in part.
- No change for accounts without documented trades.

**Non-Goals:**

- Checking or repairing existing trades. The user confirmed that the existing data is fine.
- Existing defects outside this path, see "Known issues left out".
- Stable ids for undocumented trades. They can get a new id on a rebuild, as today.

## Decisions

### D1: Keep the documented share, merge the rest

For each split family with a live row on a documented trade, open or closed, the rows of documented trades stay. All other split rows are deleted and replaced by one remainder row under the root execution, with the uncovered quantity and commission. The root stays soft-deleted.

Alternatives:

- *Keep all rows of the family.* This was the first version. With three spreads closed by one order the rows are split again on every import and grow without limit. An older purchase that arrives later also fragments undocumented trades.
- *Restore the parent next to the kept row.* Counts the quantity twice.
- *Reduce the quantity of the parent.* Changes broker data in the imported row.

### D2: Holders of a share are not a fallback match target

Trades from one purchase share contract and opening time, which is the fallback key for matching. Documented trades that hold a row of a protected family are removed from that lookup and from the skip check. Open documented trades are still found through their own execution. The same applies to every documented trade that owns executions, because it is either isolated from the rebuild or found through them. Another position with the same key, for example from a fill in the same second, is always a different trade. Documented trades without executions are matched as before.

### D3: The remainder carries the root's data

Split rows have no `source_id`, and only the first child holds the parent's P&L. The remainder row is stored with its share of the root's P&L. Order id and net cash share are looked up through the root while the aggregation input is built, for every row of the family. Kept rows are not changed in the database, apart from `parent_id`, which points directly to the root.

Two special cases:

- **Flip.** In the aggregator a P&L value marks a closing execution, and the P&L of the trade is only computed when the mark is set. The remainder of a flip carries it while it still contains a closing part, which is decided by comparing the direction of each replaced row with the direction of its trade. Without this rule the opening part would be taken for a sale without a purchase and dropped, or a second trade closed by the same flip would lose its P&L.
- **Order.** Rows without `source_id` sort last within the same second. A sale could then come before its purchase. When protected families exist, all rows are ordered by time and by the source id of the row or its root. Within a family the remainder comes before the row of an open documented trade, because the sold parts were consumed first.

### D4: Partial sale of an open documented trade

Two places drop the rest today: the skip check treats it as protected, and the linking step never splits an execution of a documented trade. The skip check no longer applies to a position that is built from an execution of an open documented trade. The linking step may split such an execution when it is used by more than one trade and the documented trade keeps one part. It may also move an execution that only the open rest uses, which happens when a merged trade owns several purchases.

The documented trade becomes the closed part, as it does today.

### D6: The rest inherits the documentation

The user decided that the rest of a partly sold documented trade inherits its documentation. The copied fields are journal, playbook, rating and tags. These are the fields the app already passes on to open siblings when a trade is documented (`propagate_metadata_to_open_position_group`), so documenting before and after a partial sale gives the same result.

The copy happens once, when the import creates the new trade. Later imports do not touch it, so changes to either trade stay separate. If one import brings several partial sales, every trade created from the documented one inherits. Notes, images, chart link and annotations stay on the documented trade, as with the existing propagation.

### D5: Overwrite does not remove a documented share

Documented trades stay isolated during an overwrite import, so removing their share would cause the same damage. A `user_modified` row on a documented trade therefore survives an overwrite import. This differs from today and is written into the overwrite requirement.

## Risks / Trade-offs

- [A manually changed quantity on a kept row makes the remainder too large or too small] → The remainder is never negative. Only edited split rows are affected.
- [A split row that was merged by hand with another execution is not recognised as a share] → The quantity is counted twice, as it is today. Rare; left unchanged.
- [An edited share carries more commission than the broker reported] → The remainder gets no commission instead of a negative one, which would stop the import.
- [Open trades merged by hand are divided again by the next import] → Each part keeps its own execution and the documentation. Before this change the parts were left with wrong quantities.
- [An older purchase arrives after a flip whose closing part is documented] → The trade closed by the rest of the flip has no P&L until the next import, which recognises the closing part. The same happens when an undocumented trade closed by such a flip is deleted. Rare; accepted.
- [A sale larger than all known purchases, with a documented trade involved] → The surplus is linked to the undocumented trade instead of being reported. Existing behaviour for incomplete history.
- [Hidden effect on large real histories] → Golden files and the sequential import regression must pass unchanged. A run against a copy of real data before release is recommended.

## Known issues left out

Found during the review, present on v1.27.0, independent of this change:

- Closing one of two identical spreads that were opened in one order marks the whole combo as closed, documented or not. Reproduced. Fixed separately, right after this change; see `backend/tests/integration/test_combo_partial_close.py`.
- Re-aggregating a spread that shares its closing order with another one doubles its P&L and clears that of the sibling. Reproduced.
- Editing one share of a split execution by hand removes the P&L of its trade on the next import. Without a documented trade in the family the sibling also loses its share of the execution. Reproduced.
- Splitting a manual execution by hand could lose it on the next import. From reading the code, not reproduced.
- The key for documented trades is looked up per portfolio, not per account. From reading the code, not reproduced.

## Migration Plan

No schema change. Rollback is reverting the code. The change takes effect with the first import after the update.
