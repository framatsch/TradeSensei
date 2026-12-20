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

import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ImportForm } from "@/components/imports/ImportForm";
import { syncAccountApiV1BrokerSyncAccountIdPost } from "@/lib/api";
import { client } from "@/lib/api/client.gen";
import { capabilityFor } from "@/components/imports/ImportCapability";
import { useAccounts, useUpdateAccount } from "@/hooks/useAccounts";
import type { Account } from "@/lib/types";

jest.mock("@/hooks/useAccounts", () => ({
  useAccounts: jest.fn(),
  useUpdateAccount: jest.fn(),
}));

jest.mock("@/stores/portfolioStore", () => ({
  usePortfolioStore: (selector: (state: { activePortfolioId: string | null }) => unknown) =>
    selector({ activePortfolioId: "portfolio-1" }),
}));

jest.mock("@/lib/api/client.gen", () => ({
  client: {
    getConfig: jest.fn().mockReturnValue({ baseUrl: "" }),
  },
}));

jest.mock("@/lib/api", () => ({
  syncAccountApiV1BrokerSyncAccountIdPost: jest.fn().mockResolvedValue({
    data: {
      data: {
        imported_count: 0,
        skipped_count: 0,
        errors: [],
      },
    },
    error: null,
  }),
}));

jest.mock("@/lib/api/sdk.gen", () => ({
  createSnaptradePortalUrlApiV1PortfoliosPortfolioIdAccountsSnaptradePortalUrlPost: jest.fn(),
}));

const mockPortal = jest.requireMock("@/lib/api/sdk.gen")
  .createSnaptradePortalUrlApiV1PortfoliosPortfolioIdAccountsSnaptradePortalUrlPost as jest.Mock;
const mockUseAccounts = useAccounts as jest.Mock;
const mockUseUpdateAccount = useUpdateAccount as jest.Mock;
const mockSyncAccount = jest.mocked(syncAccountApiV1BrokerSyncAccountIdPost);

function makeAccount(overrides: Partial<Account>): Account {
  return {
    id: "account-1",
    user_id: "user-1",
    portfolio_id: "portfolio-1",
    name: "Broker Account",
    account_number: null,
    type: "ibkr",
    currency: "USD",
    is_active: true,
    has_api_keys: true,
    settings: {
      sync_days: 30,
      flex_from_date_preset: "ytd",
      flex_custom_from_date: null,
    },
    created_at: "2024-01-01T00:00:00Z",
    ...overrides,
  };
}

function renderForm() {
  const queryClient = new QueryClient();
  return render(
    <QueryClientProvider client={queryClient}>
      <ImportForm />
    </QueryClientProvider>,
  );
}

describe("ImportForm sync parameter mapping", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2026-07-18T12:00:00Z"));
    mockUseUpdateAccount.mockReturnValue({
      mutateAsync: jest.fn().mockResolvedValue({}),
      isPending: false,
    });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("sends from_date for IBKR sync", async () => {
    mockUseAccounts.mockReturnValue({
      data: [makeAccount({ id: "ibkr-account", name: "IBKR Main", type: "ibkr" })],
      isLoading: false,
      isError: false,
    });

    renderForm();

    expect(screen.getByDisplayValue("IBKR Main (IBKR)")).toHaveValue("ibkr-account");
    fireEvent.click(screen.getByRole("button", { name: "Sync IBKR Trades" }));

    await waitFor(() => expect(mockSyncAccount).toHaveBeenCalledWith({
      client,
      path: { account_id: "ibkr-account" },
      query: { days: 199, from_date: "20260101" },
    }));
    expect(await screen.findByRole("button", { name: "Start new sync" })).toBeInTheDocument();
  });

  it("sends days only for Schwab sync", async () => {
    mockUseAccounts.mockReturnValue({
      data: [makeAccount({ id: "schwab-account", name: "Schwab IRA", type: "schwab" })],
      isLoading: false,
      isError: false,
    });

    renderForm();

    expect(screen.getByDisplayValue("Schwab IRA (Schwab)")).toHaveValue("schwab-account");
    fireEvent.click(screen.getByRole("button", { name: "Sync Schwab Trades" }));

    await waitFor(() => expect(mockSyncAccount).toHaveBeenCalledWith({
      client,
      path: { account_id: "schwab-account" },
      query: { days: 199 },
    }));
    expect(await screen.findByRole("button", { name: "Start new sync" })).toBeInTheDocument();
  });

  it("shows the token-service re-authorization message without a SnapTrade reconnect action", async () => {
    mockUseAccounts.mockReturnValue({
      data: [makeAccount({ id: "schwab-account", name: "Schwab IRA", type: "schwab" })],
      isLoading: false,
      isError: false,
    });
    mockSyncAccount.mockResolvedValueOnce({
      data: undefined,
      error: {
        detail: {
          code: "SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED",
          message: "Re-authorize Schwab at the token service, then sync again.",
          authorization_id: null,
        },
      },
    } as never);

    renderForm();
    fireEvent.click(screen.getByRole("button", { name: "Sync Schwab Trades" }));

    const message = await screen.findByTestId("schwab-token-service-reauth");
    expect(message).toHaveTextContent("Re-authorize Schwab at the token service, then sync again.");
    expect(screen.queryByTestId("snaptrade-reconnect-brokerage")).not.toBeInTheDocument();
    expect(screen.queryByText(/Reconnect brokerage/i)).not.toBeInTheDocument();
  });

  it("accepts JSON and CSV for generic accounts without sync controls or credential warnings", () => {
    mockUseAccounts.mockReturnValue({
      data: [makeAccount({ type: "generic", has_api_keys: false })],
      isLoading: false,
      isError: false,
    });
    const { container } = renderForm();

    expect(container.querySelector('input[type="file"]')).toHaveAttribute("accept", ".json,.csv");
    expect(screen.getByText(/JSON or CSV in the Trade Sensei Execution Format/)).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Sync via API" })).not.toBeInTheDocument();
    expect(screen.queryByText(/No API credentials stored/)).not.toBeInTheDocument();
    expect(capabilityFor("generic")).toEqual({ maxWindowDays: 0, syncParam: { kind: "none" } });
    expect(mockSyncAccount).not.toHaveBeenCalled();
  });

  describe("SnapTrade", () => {
    const linked = {
      snaptrade_account_id: "sub-1",
      authorization_id: "auth-1",
      institution_name: "Schwab",
    };

    it("prefills the start date from the last sync minus 3 days and sends from_date", async () => {
      mockUseAccounts.mockReturnValue({
        data: [
          makeAccount({
            id: "st-account",
            name: "ST",
            type: "snaptrade",
            snaptrade_link: linked,
            settings: {
              sync_days: 30,
              flex_from_date_preset: "ytd",
              flex_custom_from_date: null,
              snaptrade_last_sync_at: "2026-07-10T08:00:00Z",
            },
          }),
        ],
        isLoading: false,
        isError: false,
      });

      renderForm();

      const input = screen.getByTestId("snaptrade-from-date");
      expect(input).toHaveValue("2026-07-07");
      expect(screen.queryByText(/Save as default/)).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Sync SnapTrade Trades" }));

      await waitFor(() =>
        expect(mockSyncAccount).toHaveBeenCalledWith({
          client,
          path: { account_id: "st-account" },
          query: { from_date: "20260707" },
        }),
      );
    });

    it("clearing the date requests full history (no from_date, no days)", async () => {
      mockUseAccounts.mockReturnValue({
        data: [
          makeAccount({
            id: "st-account",
            name: "ST",
            type: "snaptrade",
            snaptrade_link: linked,
            settings: {
              sync_days: 30,
              flex_from_date_preset: "ytd",
              flex_custom_from_date: null,
              snaptrade_last_sync_at: "2026-07-10T08:00:00Z",
            },
          }),
        ],
        isLoading: false,
        isError: false,
      });

      renderForm();
      fireEvent.change(screen.getByTestId("snaptrade-from-date"), { target: { value: "" } });
      fireEvent.click(screen.getByRole("button", { name: "Sync SnapTrade Trades" }));

      await waitFor(() =>
        expect(mockSyncAccount).toHaveBeenCalledWith({
          client,
          path: { account_id: "st-account" },
          query: {},
        }),
      );
    });

    it("starts empty (full history) when never synced and has no tabs or upload", () => {
      mockUseAccounts.mockReturnValue({
        data: [makeAccount({ type: "snaptrade", snaptrade_link: linked })],
        isLoading: false,
        isError: false,
      });
      const { container } = renderForm();

      expect(screen.getByTestId("snaptrade-from-date")).toHaveValue("");
      expect(screen.queryByRole("tab")).not.toBeInTheDocument();
      expect(container.querySelector('input[type="file"]')).toBeNull();
    });

    it("warns when the account is unlinked", () => {
      mockUseAccounts.mockReturnValue({
        data: [makeAccount({ type: "snaptrade", has_api_keys: false, snaptrade_link: null })],
        isLoading: false,
        isError: false,
      });
      renderForm();

      expect(screen.getByTestId("snaptrade-unlinked-warning")).toBeInTheDocument();
      expect(screen.queryByTestId("snaptrade-sync-button")).not.toBeInTheDocument();
    });

    it("shows the expired-authorization callout and reconnects in a new tab", async () => {
      mockUseAccounts.mockReturnValue({
        data: [makeAccount({ id: "st-account", type: "snaptrade", snaptrade_link: linked })],
        isLoading: false,
        isError: false,
      });
      mockSyncAccount.mockResolvedValueOnce({
        data: undefined,
        error: {
          detail: { code: "SNAPTRADE_AUTHORIZATION_EXPIRED", message: "expired", authorization_id: "auth-9" },
        },
      } as never);
      mockPortal.mockResolvedValueOnce({ data: { data: { redirect_uri: "https://portal.example/x" } }, error: null });
      const openSpy = jest.spyOn(window, "open").mockImplementation(() => null);

      renderForm();
      fireEvent.click(screen.getByRole("button", { name: "Sync SnapTrade Trades" }));
      expect(await screen.findByTestId("snaptrade-expired-callout")).toBeInTheDocument();

      fireEvent.click(screen.getByTestId("snaptrade-reconnect-brokerage"));

      await waitFor(() => expect(openSpy).toHaveBeenCalledWith("https://portal.example/x", "_blank", "noopener,noreferrer"));
      expect(mockPortal.mock.calls[0][0]).toMatchObject({
        path: { portfolio_id: "portfolio-1" },
        body: { account_id: "st-account", reconnect_authorization_id: "auth-9" },
      });
      openSpy.mockRestore();
    });

    it("surfaces reconnect portal errors when opening the reconnect URL fails", async () => {
      mockUseAccounts.mockReturnValue({
        data: [makeAccount({ id: "st-account", type: "snaptrade", snaptrade_link: linked })],
        isLoading: false,
        isError: false,
      });
      mockSyncAccount.mockResolvedValueOnce({
        data: undefined,
        error: {
          detail: { code: "SNAPTRADE_AUTHORIZATION_EXPIRED", message: "expired", authorization_id: "auth-9" },
        },
      } as never);
      mockPortal.mockResolvedValueOnce({ data: undefined, error: { detail: "SnapTrade unavailable" } });

      renderForm();
      fireEvent.click(screen.getByRole("button", { name: "Sync SnapTrade Trades" }));
      expect(await screen.findByTestId("snaptrade-expired-callout")).toBeInTheDocument();

      fireEvent.click(screen.getByTestId("snaptrade-reconnect-brokerage"));

      expect(await screen.findByTestId("snaptrade-reconnect-error")).toHaveTextContent("SnapTrade unavailable");
    });
  });
});
