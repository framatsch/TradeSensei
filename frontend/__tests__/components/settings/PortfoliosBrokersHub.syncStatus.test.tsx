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
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PortfoliosBrokersHub } from "@/components/settings/PortfoliosBrokersHub";
import { usePortfolios } from "@/hooks/usePortfolios";
import { useSettings, useUpdateSettings } from "@/hooks/useSettings";
import { useAccounts } from "@/hooks/useAccounts";
import { THEME_COLORS } from "@/lib/constants/colors";
import type { Account } from "@/lib/types";
import "@testing-library/jest-dom";

jest.mock("@/hooks/usePortfolios");
jest.mock("@/hooks/useSettings");
jest.mock("@/hooks/useAccounts");
jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: jest.fn() }),
  usePathname: () => "/dashboard/settings",
}));
jest.mock("@/lib/api/client.gen", () => ({
  client: { post: jest.fn(), patch: jest.fn() },
}));

const portfolio = {
  id: "port-1",
  user_id: "user-1",
  name: "Main",
  base_currency: "USD",
  color_hex: THEME_COLORS[0],
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const baseAccount: Account = {
  id: "acct-1",
  user_id: "user-1",
  portfolio_id: "port-1",
  name: "IBKR Paper",
  account_number: "DU123",
  type: "ibkr",
  currency: "USD",
  is_active: true,
  has_api_keys: true,
  settings: {
    sync_days: 30,
    flex_from_date_preset: "ytd",
    flex_custom_from_date: null,
    scheduled_sync_enabled: true,
    scheduled_sync_time: "07:00",
  },
  created_at: "2026-01-01T00:00:00Z",
};

function renderWithAccount(account: Account) {
  (usePortfolios as jest.Mock).mockReturnValue({ portfolios: [portfolio], isLoading: false, isError: false });
  (useSettings as jest.Mock).mockReturnValue({ data: { default_portfolio_id: "port-1" }, isLoading: false });
  (useUpdateSettings as jest.Mock).mockReturnValue({ mutate: jest.fn(), mutateAsync: jest.fn() });
  (useAccounts as jest.Mock).mockReturnValue({ data: [account], isLoading: false, isError: false });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <PortfoliosBrokersHub />
    </QueryClientProvider>,
  );
}

describe("PortfoliosBrokersHub — Sync status", () => {
  it("shows Auto badge and last success including zero counts", () => {
    renderWithAccount({
      ...baseAccount,
      last_sync_success: {
        trigger: "scheduled",
        started_at: "2026-12-22T07:00:00Z",
        finished_at: "2026-12-22T07:00:12Z",
        trades_created: 0,
        executions_created: 0,
      },
    });

    expect(screen.getByText("Auto 07:00")).toBeInTheDocument();
    expect(screen.getByText("Last sync")).toBeInTheDocument();
    expect(screen.getByText("0 trades, 0 executions")).toBeInTheDocument();
  });

  it("shows last error when no success exists", () => {
    renderWithAccount({
      ...baseAccount,
      last_sync_error: {
        trigger: "scheduled",
        started_at: "2026-12-22T07:00:00Z",
        finished_at: "2026-12-22T07:00:05Z",
        error_message: "IBKR connection refused",
      },
    });

    expect(screen.queryByText("Last sync")).not.toBeInTheDocument();
    expect(screen.getByText("IBKR connection refused")).toBeInTheDocument();
  });

  it("shows both last success and last error when error is newer", () => {
    renderWithAccount({
      ...baseAccount,
      last_sync_success: {
        trigger: "scheduled",
        started_at: "2026-12-21T07:00:00Z",
        finished_at: "2026-12-21T07:00:10Z",
        trades_created: 2,
        executions_created: 4,
      },
      last_sync_error: {
        trigger: "scheduled",
        started_at: "2026-12-22T07:00:00Z",
        finished_at: null,
        error_message: "Interrupted",
      },
    });

    expect(screen.getByText("2 trades, 4 executions")).toBeInTheDocument();
    expect(screen.getByText("Interrupted")).toBeInTheDocument();
  });

  it("hides last error when last success is newer than error", () => {
    renderWithAccount({
      ...baseAccount,
      last_sync_success: {
        trigger: "manual",
        started_at: "2026-12-22T08:00:00Z",
        finished_at: "2026-12-22T08:00:10Z",
        trades_created: 1,
        executions_created: 2,
      },
      last_sync_error: {
        trigger: "scheduled",
        started_at: "2026-12-22T07:00:00Z",
        finished_at: "2026-12-22T07:00:05Z",
        error_message: "Old error",
      },
    });

    expect(screen.getByText("1 trades, 2 executions")).toBeInTheDocument();
    expect(screen.queryByText("Old error")).not.toBeInTheDocument();
  });
});
