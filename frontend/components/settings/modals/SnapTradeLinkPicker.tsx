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

import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { extractApiError } from "@/lib/apiErrors";
import {
  openPortalInNewTab,
  useSnapTradePortalUrl,
  useSnapTradeSubAccounts,
  type SnapTradeCredentialsInput,
} from "@/hooks/useSnapTradeLink";

const BUTTON_CLASS =
  "inline-flex items-center gap-2 px-3 py-1.5 text-xs font-medium border border-border rounded-md hover:bg-muted/50 disabled:opacity-50 transition-colors text-foreground";

interface Props {
  /** Portfolio used for the SnapTrade discovery endpoints. */
  portfolioId: string;
  /** Credentials to use; `null` while none are available yet. */
  credentials: SnapTradeCredentialsInput | null;
  /** Changing this value clears loaded sub-accounts and the selection. */
  resetKey: string;
  disabled?: boolean;
  selectedId: string;
  onSelect: (snaptradeAccountId: string) => void;
}

/**
 * Optional "Load sub-accounts" picker plus "Connect brokerage" for the create
 * modal. Occupied sub-accounts are disabled and show the owning account.
 */
export function SnapTradeLinkPicker({ portfolioId, credentials, resetKey, disabled, selectedId, onSelect }: Props) {
  const subAccounts = useSnapTradeSubAccounts(portfolioId);
  const portalUrl = useSnapTradePortalUrl(portfolioId);
  const [portalHint, setPortalHint] = useState(false);
  const { reset: resetSubAccounts } = subAccounts;
  const { reset: resetPortal } = portalUrl;

  useEffect(() => {
    resetSubAccounts();
    resetPortal();
    setPortalHint(false);
    onSelect("");
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset only when the credential source changes
  }, [resetKey]);

  const handleConnect = async () => {
    if (!credentials) return;
    const url = await portalUrl.mutateAsync({ ...credentials });
    openPortalInNewTab(url);
    setPortalHint(true);
  };

  const error = subAccounts.error ?? portalUrl.error;

  return (
    <div className="space-y-3" data-testid="snaptrade-link-picker">
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className={BUTTON_CLASS}
          disabled={disabled || !credentials || subAccounts.isPending}
          onClick={() => credentials && subAccounts.mutate({ ...credentials })}
          data-testid="snaptrade-load-sub-accounts"
        >
          {subAccounts.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Load sub-accounts
        </button>
        <button
          type="button"
          className={BUTTON_CLASS}
          disabled={disabled || !credentials || portalUrl.isPending}
          onClick={() => void handleConnect().catch(() => undefined)}
          data-testid="snaptrade-connect-brokerage"
        >
          {portalUrl.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Connect brokerage
        </button>
      </div>

      {portalHint && (
        <p className="text-xs text-muted-foreground" data-testid="snaptrade-portal-hint">
          Finish connecting in the new tab, close it, then click &ldquo;Load sub-accounts&rdquo;.
        </p>
      )}

      {error && (
        <p className="text-xs text-danger" data-testid="snaptrade-picker-error">
          {extractApiError(error, "SnapTrade request failed.")}
        </p>
      )}

      {subAccounts.data && subAccounts.data.length === 0 && (
        <p className="text-xs text-muted-foreground">No sub-accounts found. Connect a brokerage first.</p>
      )}

      {subAccounts.data && subAccounts.data.length > 0 && (
        <div className="space-y-1.5">
          <label className="block text-xs font-medium text-muted-foreground" htmlFor="snaptrade-sub-account">
            Link to sub-account (optional)
          </label>
          <select
            id="snaptrade-sub-account"
            value={selectedId}
            disabled={disabled}
            onChange={(e) => onSelect(e.target.value)}
            className="w-full px-3 py-2 bg-background border border-border rounded-md text-foreground text-sm focus:outline-none focus:ring-2 focus:ring-primary/50"
            data-testid="snaptrade-sub-account-select"
          >
            <option value="">— Create unlinked, link later —</option>
            {subAccounts.data.map((sub) => {
              const occupied = !!sub.linked_account_id;
              const owner = occupied
                ? ` — linked to ${sub.linked_account_name ?? "another account"}${sub.linked_portfolio_name ? ` (${sub.linked_portfolio_name})` : ""}`
                : "";
              return (
                <option key={sub.snaptrade_account_id} value={sub.snaptrade_account_id} disabled={occupied}>
                  {`${sub.institution_name ?? "Brokerage"} · ${sub.name ?? "Account"} ${sub.number_masked ?? ""}`.trim()}
                  {sub.authorization_disabled ? " (connection disabled)" : ""}
                  {owner}
                </option>
              );
            })}
          </select>
        </div>
      )}
    </div>
  );
}
