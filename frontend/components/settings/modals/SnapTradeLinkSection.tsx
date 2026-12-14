/*
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Affero General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU Affero General Public License for more details.
 *
 * You should have received a copy of the GNU Affero General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

"use client";

import { useState } from "react";
import { Loader2, RefreshCw } from "lucide-react";
import { toast } from "react-hot-toast";
import { extractApiError } from "@/lib/apiErrors";
import {
  openPortalInNewTab,
  useLinkSnapTradeAccount,
  useSnapTradeLiveStatus,
  useSnapTradePortalUrl,
  useSnapTradeSubAccounts,
  useUnlinkSnapTradeAccount,
} from "@/hooks/useSnapTradeLink";
import type { Account } from "@/lib/types";

const BUTTON_CLASS =
  "inline-flex items-center gap-2 px-3 py-1.5 text-xs font-medium border border-border rounded-md hover:bg-muted/50 disabled:opacity-50 transition-colors text-foreground";

interface Props {
  account: Account;
}

/**
 * Link status and actions for a SnapTrade account inside the edit modal:
 * live status (non-blocking), change link, unlink and reconnect via the
 * Connection Portal in a new tab.
 */
export function SnapTradeLinkSection({ account }: Props) {
  const portfolioId = account.portfolio_id ?? undefined;
  const link = account.snaptrade_link ?? null;
  const status = useSnapTradeLiveStatus(account, true);
  const subAccounts = useSnapTradeSubAccounts(portfolioId);
  const portalUrl = useSnapTradePortalUrl(portfolioId);
  const linkMutation = useLinkSnapTradeAccount();
  const unlinkMutation = useUnlinkSnapTradeAccount();
  const [choosing, setChoosing] = useState(false);
  const [selectedId, setSelectedId] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);

  if (!portfolioId) return null;

  const run = async (action: () => Promise<unknown>, fallback: string) => {
    setActionError(null);
    try {
      await action();
    } catch (err) {
      setActionError(extractApiError(err, fallback));
    }
  };

  const handleReconnect = () =>
    run(async () => {
      const url = await portalUrl.mutateAsync({
        account_id: account.id,
        reconnect_authorization_id: link?.authorization_id ?? null,
      });
      openPortalInNewTab(url);
    }, "Could not open the connection portal.");

  const handleConnectNew = () =>
    run(async () => {
      const url = await portalUrl.mutateAsync({ account_id: account.id });
      openPortalInNewTab(url);
    }, "Could not open the connection portal.");

  const handleLoadSubAccounts = () => {
    setChoosing(true);
    setSelectedId("");
    void run(() => subAccounts.mutateAsync({ account_id: account.id }), "Could not load sub-accounts.");
  };

  const handleLink = () =>
    run(async () => {
      await linkMutation.mutateAsync({ portfolioId, accountId: account.id, snaptradeAccountId: selectedId });
      toast.success("SnapTrade account linked");
      setChoosing(false);
    }, "Could not link the account.");

  const handleUnlink = () =>
    run(async () => {
      await unlinkMutation.mutateAsync({ portfolioId, accountId: account.id });
      toast.success("SnapTrade account unlinked");
    }, "Could not unlink the account.");

  const live = status.data;
  const disabled = live?.authorization_disabled === true;

  return (
    <div className="border border-border rounded-lg p-4 space-y-3" data-testid="snaptrade-link-section">
      <p className="text-xs font-semibold text-muted-foreground">SnapTrade Link</p>

      {link ? (
        <div className="space-y-1 text-sm text-foreground">
          <p data-testid="snaptrade-link-institution">
            {link.institution_name ?? "Brokerage"}
            {account.account_number && <span className="font-mono tabular-nums text-muted-foreground"> · {account.account_number}</span>}
          </p>
          <p className="text-xs text-muted-foreground" data-testid="snaptrade-link-status">
            {status.isPending && "Checking connection…"}
            {status.isError && "Status unavailable"}
            {status.isSuccess && (live ? (disabled ? "Connection disabled — reconnect required" : "Connection active") : "Sub-account not found at SnapTrade")}
            {status.isError && (
              <button
                type="button"
                onClick={() => void status.refetch()}
                className="ml-2 inline-flex items-center gap-1 text-primary hover:underline"
                data-testid="snaptrade-status-refresh"
              >
                <RefreshCw className="h-3 w-3" /> Refresh
              </button>
            )}
          </p>
        </div>
      ) : (
        <p className="text-xs text-muted-foreground" data-testid="snaptrade-unlinked">
          Not linked to a brokerage sub-account yet. Sync is unavailable until you link one.
        </p>
      )}

      <div className="flex flex-wrap gap-2">
        {link && (
          <button type="button" className={BUTTON_CLASS} onClick={() => void handleReconnect()} disabled={portalUrl.isPending} data-testid="snaptrade-reconnect">
            {portalUrl.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Reconnect
          </button>
        )}
        {!link && (
          <button type="button" className={BUTTON_CLASS} onClick={() => void handleConnectNew()} disabled={portalUrl.isPending} data-testid="snaptrade-connect">
            Connect brokerage
          </button>
        )}
        <button type="button" className={BUTTON_CLASS} onClick={handleLoadSubAccounts} disabled={subAccounts.isPending} data-testid="snaptrade-change-link">
          {link ? "Change link" : "Link sub-account"}
        </button>
        {link && (
          <button type="button" className={BUTTON_CLASS} onClick={() => void handleUnlink()} disabled={unlinkMutation.isPending} data-testid="snaptrade-unlink">
            Unlink
          </button>
        )}
      </div>
      {link && (
        <p className="text-xs text-muted-foreground">
          Unlinking keeps your trades and journal entries; you can re-link the same sub-account later.
        </p>
      )}

      {choosing && subAccounts.data && (
        <div className="space-y-2">
          <select
            aria-label="SnapTrade sub-account"
            value={selectedId}
            onChange={(e) => setSelectedId(e.target.value)}
            className="w-full px-3 py-2 bg-background border border-border rounded-md text-foreground text-sm"
            data-testid="snaptrade-edit-sub-account-select"
          >
            <option value="">— Select sub-account —</option>
            {subAccounts.data.map((sub) => {
              const takenByOther = !!sub.linked_account_id && sub.linked_account_id !== account.id;
              return (
                <option key={sub.snaptrade_account_id} value={sub.snaptrade_account_id} disabled={takenByOther}>
                  {`${sub.institution_name ?? "Brokerage"} · ${sub.name ?? "Account"} ${sub.number_masked ?? ""}`.trim()}
                  {takenByOther ? ` — linked to ${sub.linked_account_name ?? "another account"}${sub.linked_portfolio_name ? ` (${sub.linked_portfolio_name})` : ""}` : ""}
                </option>
              );
            })}
          </select>
          <button type="button" className={BUTTON_CLASS} disabled={!selectedId || linkMutation.isPending} onClick={() => void handleLink()} data-testid="snaptrade-confirm-link">
            {linkMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Link
          </button>
        </div>
      )}

      {actionError && (
        <p className="text-xs text-danger" data-testid="snaptrade-section-error">{actionError}</p>
      )}
    </div>
  );
}
