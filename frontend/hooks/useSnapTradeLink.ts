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

/**
 * React Query hooks for SnapTrade credential reuse, sub-account discovery,
 * Connection Portal URLs and account linking. The consumer key never reaches
 * the browser except while the user types it.
 */

"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { client } from "@/lib/api/client.gen";
import {
  createSnaptradePortalUrlApiV1PortfoliosPortfolioIdAccountsSnaptradePortalUrlPost,
  linkSnaptradeAccountApiV1PortfoliosPortfolioIdAccountsAccountIdSnaptradeLinkPut,
  listSnaptradeCredentialSourcesApiV1PortfoliosPortfolioIdAccountsSnaptradeCredentialSourcesGet,
  listSnaptradeSubAccountsApiV1PortfoliosPortfolioIdAccountsSnaptradeSubAccountsPost,
  unlinkSnaptradeAccountApiV1PortfoliosPortfolioIdAccountsAccountIdSnaptradeLinkDelete,
} from "@/lib/api/sdk.gen";
import type {
  SnapTradeCredentialSource,
  SnapTradeSubAccount,
} from "@/lib/api/types.gen";
import type { Account } from "@/lib/types";

export type { SnapTradeCredentialSource, SnapTradeSubAccount };

/** Credentials for discovery calls: typed values win, else the stored ones of `account_id`. */
export interface SnapTradeCredentialsInput {
  properties?: Record<string, string> | null;
  account_id?: string | null;
}

export const SNAPTRADE_AUTHORIZATION_EXPIRED = "SNAPTRADE_AUTHORIZATION_EXPIRED";

/** Owned SnapTrade accounts (all portfolios) whose stored key can be reused. */
export function useSnapTradeCredentialSources(portfolioId: string | undefined, enabled = true) {
  return useQuery<SnapTradeCredentialSource[], Error>({
    queryKey: ["snaptrade-credential-sources", portfolioId],
    queryFn: async () => {
      const { data, error } =
        await listSnaptradeCredentialSourcesApiV1PortfoliosPortfolioIdAccountsSnaptradeCredentialSourcesGet({
          client,
          path: { portfolio_id: portfolioId as string },
        });
      if (error || !data) throw error ?? new Error("Request failed: no data returned");
      return data.data;
    },
    enabled: enabled && !!portfolioId,
    staleTime: 60_000,
    retry: false,
  });
}

/** Loads SnapTrade sub-accounts on demand (secrets may travel in the body, hence a mutation). */
export function useSnapTradeSubAccounts(portfolioId: string | undefined) {
  return useMutation<SnapTradeSubAccount[], Error, SnapTradeCredentialsInput>({
    mutationFn: async (input) => {
      const { data, error } =
        await listSnaptradeSubAccountsApiV1PortfoliosPortfolioIdAccountsSnaptradeSubAccountsPost({
          client,
          path: { portfolio_id: portfolioId as string },
          body: input,
        });
      if (error || !data) throw error ?? new Error("Request failed: no data returned");
      return data.data;
    },
  });
}

/** Live link status of one stored SnapTrade account (disabled connection, institution, …). */
export function useSnapTradeLiveStatus(account: Account, enabled: boolean) {
  return useQuery<SnapTradeSubAccount | null, Error>({
    queryKey: ["snaptrade-live-status", account.id, account.snaptrade_link?.snaptrade_account_id],
    queryFn: async () => {
      const { data, error } =
        await listSnaptradeSubAccountsApiV1PortfoliosPortfolioIdAccountsSnaptradeSubAccountsPost({
          client,
          path: { portfolio_id: account.portfolio_id as string },
          body: { account_id: account.id },
        });
      if (error || !data) throw error ?? new Error("Request failed: no data returned");
      const linkedId = account.snaptrade_link?.snaptrade_account_id;
      return data.data.find((s) => s.snaptrade_account_id === linkedId) ?? null;
    },
    enabled: enabled && !!account.portfolio_id && !!account.snaptrade_link,
    staleTime: 60_000,
    retry: false,
  });
}

/** Creates a Connection Portal URL (valid ~5 minutes); pass `reconnect_authorization_id` to reconnect. */
export function useSnapTradePortalUrl(portfolioId: string | undefined) {
  return useMutation<string, Error, SnapTradeCredentialsInput & { reconnect_authorization_id?: string | null }>({
    mutationFn: async (input) => {
      const { data, error } =
        await createSnaptradePortalUrlApiV1PortfoliosPortfolioIdAccountsSnaptradePortalUrlPost({
          client,
          path: { portfolio_id: portfolioId as string },
          body: input,
        });
      if (error || !data) throw error ?? new Error("Request failed: no data returned");
      return data.data.redirect_uri;
    },
  });
}

export function useLinkSnapTradeAccount() {
  const qc = useQueryClient();
  return useMutation<Account, Error, { portfolioId: string; accountId: string; snaptradeAccountId: string }>({
    mutationFn: async ({ portfolioId, accountId, snaptradeAccountId }) => {
      const { data, error } =
        await linkSnaptradeAccountApiV1PortfoliosPortfolioIdAccountsAccountIdSnaptradeLinkPut({
          client,
          path: { portfolio_id: portfolioId, account_id: accountId },
          body: { snaptrade_account_id: snaptradeAccountId },
        });
      if (error || !data) throw error ?? new Error("Request failed: no data returned");
      return data.data as unknown as Account;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["accounts"] });
      void qc.invalidateQueries({ queryKey: ["snaptrade-live-status"] });
      void qc.invalidateQueries({ queryKey: ["snaptrade-credential-sources"] });
    },
  });
}

export function useUnlinkSnapTradeAccount() {
  const qc = useQueryClient();
  return useMutation<Account, Error, { portfolioId: string; accountId: string }>({
    mutationFn: async ({ portfolioId, accountId }) => {
      const { data, error } =
        await unlinkSnaptradeAccountApiV1PortfoliosPortfolioIdAccountsAccountIdSnaptradeLinkDelete({
          client,
          path: { portfolio_id: portfolioId, account_id: accountId },
        });
      if (error || !data) throw error ?? new Error("Request failed: no data returned");
      return data.data as unknown as Account;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["accounts"] });
      void qc.invalidateQueries({ queryKey: ["snaptrade-live-status"] });
    },
  });
}

/** Opens a Connection Portal URL in a new tab without leaking the opener. */
export function openPortalInNewTab(url: string): void {
  window.open(url, "_blank", "noopener,noreferrer");
}
