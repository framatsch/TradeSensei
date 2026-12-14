# SnapTrade Setup - Trade Sensei

**How to import trades from Schwab, IBKR and other brokerages through SnapTrade**

**Status:** Current

---

## Overview

A **SnapTrade** account in Trade Sensei maps to exactly **one** SnapTrade
brokerage sub-account. Trade Sensei reads the sub-account's transactions through
the SnapTrade API using your own **Personal key** and imports them through the
same pipeline as file uploads (idempotent re-syncs, FIFO trade rebuild).

- **Read only.** Trade Sensei never places orders.
- **Personal key = your own accounts.** SnapTrade intends Personal keys for
  personal use, i.e. a self-hosted / own-instance Trade Sensei. Do not hand your
  key to other people.
- **Data freshness.** SnapTrade refreshes data once a day with about one day of
  delay. Today's fills are usually not available yet.

## 1. Create a Personal key

1. Sign in to the SnapTrade Dashboard and create a free **Personal** API key.
2. Note the **Client ID** and the **Consumer Key**.

## 2. Create the first SnapTrade account

1. **Settings → Portfolios & Brokers → Add account**, type **SnapTrade**.
2. Enter **Client ID** and **Consumer Key**. The Consumer Key is **write-only**:
   once saved it is never shown again (the edit dialog shows "stored").
3. Click **Test Connection**.
4. Click **Connect brokerage** to open the SnapTrade Connection Portal in a new
   tab and connect your broker. Close the tab, then click **Load sub-accounts**.
5. Pick the sub-account to link, or leave it unlinked and link later from the
   account settings. A sub-account can be linked to **one** Trade Sensei account
   only; already linked entries are disabled.

## 3. Add further SnapTrade accounts (key reuse)

When you already have a SnapTrade account, the create dialog offers **Reuse key
from existing SnapTrade account**. The backend copies the Client ID and Consumer
Key to the new account; the key never travels to the browser. Link data, account
number and settings are **not** copied, so the new account starts unlinked.

**Rotating the key:** the key is stored per account. When you rotate it at
SnapTrade, enter the new Consumer Key in each SnapTrade account's edit dialog.

## 4. Reconnect, unlink and switching sub-accounts

| Action | Effect on trades & journal |
|---|---|
| **Reconnect** (portal, new tab) | Nothing changes. Use it when the connection expired or was disabled. |
| **Unlink** | Trades, journal entries, notes, ratings, playbooks, tags and attachments stay intact. Re-linking the **same** sub-account is allowed. |
| **Link a different sub-account** | Rejected (HTTP 409) once the account holds trades, so two brokerage accounts never mix in one FIFO ledger. |

To move to a different brokerage account, **archive (deactivate) the old
Trade Sensei account and create a new SnapTrade account**.

> **Warning — Clear All Trades.** It permanently deletes **all** journal
> entries, notes, ratings, playbooks, tags and attachments of the account. Use
> it only for disposable accounts with no annotations, never as a routine
> "re-sync" step.

An expired or disabled connection returns HTTP 409 with code
`SNAPTRADE_AUTHORIZATION_EXPIRED`; the Import page then shows a
**Reconnect brokerage** button. Retry the sync afterwards.

## 5. Syncing

- Open **Import**, select the SnapTrade account and click **Sync SnapTrade
  Trades**.
- **First sync: leave the start date empty** to fetch the full available
  history. It is recommended because closing legs without their opening
  trade would otherwise be imported as orphan closes.
- Later syncs prefill the start date with the last sync **minus 3 days**
  (SnapTrade's one-day refresh lag plus weekend/timezone settlement). Re-syncs
  are idempotent, so the overlap is harmless. Clear the field any time to
  re-sync everything.
- SnapTrade accounts have no file upload in the UI; the same JSON envelope can
  be uploaded via the API for support purposes.

## 6. What is imported

- Equity and option trades (`BUY`, `SELL`, `SELL_SHORT`, `BUY_TO_COVER`,
  `*_TO_OPEN`, `*_TO_CLOSE`), including mini options (multiplier 10).
- Option **expiration, assignment and exercise** as price-0 closing legs.
  Date-only lifecycle events are placed at 23:59:59 UTC so same-day expirations
  sort after the intraday open.
- **Execution timestamps for date-only brokers (e.g. Schwab):** when SnapTrade
  transactions return midnight UTC (`00:00:00Z`) without a time-of-day, Trade
  Sensei fetches recent executed orders (`/orders/v2`, up to 90 days) on a
  best-effort basis to restore real fill timestamps, and places any remaining
  untimed closing legs 1 second after same-day opens so FIFO ordering stays
  intact.
- The stock leg of an assignment/exercise is imported only if SnapTrade reports
  it as its own transaction; Trade Sensei does not synthesize it.

**Skipped silently:** dividends, interest, fees, taxes, transfers, deposits,
withdrawals and similar non-trade rows.
**Skipped with a warning:** unsupported instrument kinds (futures, crypto),
non-fiat currencies and unknown transaction types.
**Splits** are not imported automatically (no ratio is supplied): the sync warns
once per symbol and date, so add a corporate action manually.

SnapTrade provides no order grouping, so multi-leg orders are not detected as
combos.

## Rate limits

Personal keys allow 10 requests per minute per sub-account. Trade Sensei
throttles itself and honours `429` reset headers; a sustained limit returns HTTP
503, and you can simply retry later.
