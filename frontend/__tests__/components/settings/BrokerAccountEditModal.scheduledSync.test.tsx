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
import { act, render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrokerAccountEditModal } from "@/components/settings/modals/BrokerAccountEditModal";
import { client } from "@/lib/api/client.gen";
import * as api from "@/lib/api/index";
import type { Account } from "@/lib/types";
import "@testing-library/jest-dom";

jest.mock("@/lib/api/client.gen", () => ({
  client: {
    post: jest.fn(),
  },
}));
jest.mock("@/lib/api/index");
jest.mock("react-hot-toast", () => ({
  toast: { success: jest.fn(), error: jest.fn() },
}));

const mockClientPost = client.post as jest.Mock;
const mockUpdate = api.updateAccountApiV1PortfoliosPortfolioIdAccountsAccountIdPatch as jest.Mock;
const mockCredentials = api.getAccountCredentialsApiV1PortfoliosPortfolioIdAccountsAccountIdCredentialsGet as jest.Mock;

const BASE_ACCOUNT: Account = {
  id: "acct-ibkr",
  user_id: "user-1",
  portfolio_id: "port-1",
  name: "IBKR Paper",
  account_number: "DU12345",
  type: "ibkr",
  currency: "USD",
  is_active: true,
  has_api_keys: true,
  settings: {
    sync_days: 30,
    flex_from_date_preset: "ytd",
    flex_custom_from_date: null,
    scheduled_sync_enabled: false,
    scheduled_sync_time: "07:00",
    scheduled_sync_weekdays: [0, 1, 2, 3, 4],
    scheduled_sync_timezone: "UTC",
    scheduled_sync_lookback_days: 7,
  },
  created_at: "2026-01-01T00:00:00Z",
};

async function renderModal(account: Account = BASE_ACCOUNT) {
  const qc = new QueryClient();
  await act(async () => {
    render(
      <QueryClientProvider client={qc}>
        <BrokerAccountEditModal account={account} onClose={jest.fn()} />
      </QueryClientProvider>,
    );
  });
}

describe("BrokerAccountEditModal — Scheduled Sync", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockCredentials.mockResolvedValue({ data: { data: { properties: {} } }, error: null });
    mockUpdate.mockResolvedValue({ data: { data: {} }, error: null });
    mockClientPost.mockResolvedValue({ data: { data: { success: true } }, error: null });
  });

  it("renders switch (off), time 07:00, Mon-Fri weekdays and collapsed Advanced options for supported brokers", async () => {
    await renderModal();

    expect(screen.getByRole("switch", { name: "Automatic Sync" })).toHaveAttribute("aria-checked", "false");
    expect(screen.getByTestId("scheduled-sync-time-input")).toHaveValue("07:00");
    for (const day of [0, 1, 2, 3, 4]) {
      expect(screen.getByTestId(`scheduled-sync-weekday-${day}`)).toHaveAttribute("aria-pressed", "true");
    }
    for (const day of [5, 6]) {
      expect(screen.getByTestId(`scheduled-sync-weekday-${day}`)).toHaveAttribute("aria-pressed", "false");
    }

    expect(screen.queryByTestId("scheduled-sync-advanced-panel")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("scheduled-sync-advanced-toggle"));
    expect(screen.getByTestId("scheduled-sync-advanced-panel")).toBeInTheDocument();
    for (const days of [2, 7, 14, 30]) {
      expect(screen.getByTestId(`scheduled-sync-lookback-${days}`)).toBeInTheDocument();
    }
    expect(screen.getByTestId("scheduled-sync-lookback-7")).toHaveAttribute("aria-pressed", "true");
  });

  it.each(["manual", "generic"] as const)("hides automatic sync section for %s accounts", async (type) => {
    await renderModal({ ...BASE_ACCOUNT, type, has_api_keys: false });
    expect(screen.queryByTestId("scheduled-sync-section")).not.toBeInTheDocument();
  });

  it("runs connection test when switching on and keeps switch off with error on failure", async () => {
    mockClientPost.mockResolvedValueOnce({ data: undefined, error: { detail: "Invalid Flex token" } });
    await renderModal();

    fireEvent.click(screen.getByRole("switch", { name: "Automatic Sync" }));

    expect(await screen.findByTestId("scheduled-sync-error")).toHaveTextContent("Invalid Flex token");
    expect(screen.getByRole("switch", { name: "Automatic Sync" })).toHaveAttribute("aria-checked", "false");
    expect(mockClientPost).toHaveBeenCalledTimes(1);
  });

  it("enables automatic sync after successful connection test and saves all five schedule fields", async () => {
    await renderModal();

    fireEvent.click(screen.getByRole("switch", { name: "Automatic Sync" }));
    await waitFor(() =>
      expect(screen.getByRole("switch", { name: "Automatic Sync" })).toHaveAttribute("aria-checked", "true"),
    );

    fireEvent.click(screen.getByTestId("scheduled-sync-advanced-toggle"));
    fireEvent.click(screen.getByTestId("scheduled-sync-lookback-14"));
    fireEvent.click(screen.getByTestId("save-edit-account"));

    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1));
    expect(mockUpdate.mock.calls[0][0].body.settings).toEqual({
      scheduled_sync_enabled: true,
      scheduled_sync_time: "07:00",
      scheduled_sync_weekdays: [0, 1, 2, 3, 4],
      scheduled_sync_timezone: expect.any(String),
      scheduled_sync_lookback_days: 14,
    });
  });

  it("pauses without running connection test and keeps time, weekdays and lookback", async () => {
    await renderModal({
      ...BASE_ACCOUNT,
      settings: {
        ...BASE_ACCOUNT.settings,
        scheduled_sync_enabled: true,
        scheduled_sync_time: "08:30",
        scheduled_sync_weekdays: [0, 2, 4],
        scheduled_sync_timezone: "Europe/Berlin",
        scheduled_sync_lookback_days: 14,
      },
    });

    fireEvent.click(screen.getByRole("switch", { name: "Automatic Sync" }));
    expect(screen.getByRole("switch", { name: "Automatic Sync" })).toHaveAttribute("aria-checked", "false");
    expect(mockClientPost).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("save-edit-account"));

    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1));
    expect(mockUpdate.mock.calls[0][0].body.settings).toEqual({
      scheduled_sync_enabled: false,
      scheduled_sync_time: "08:30",
      scheduled_sync_weekdays: [0, 2, 4],
      scheduled_sync_timezone: "Europe/Berlin",
      scheduled_sync_lookback_days: 14,
    });
  });

  it("does not send a Schwab token source when stored credentials could not be loaded", async () => {
    mockCredentials.mockResolvedValue({ data: undefined, error: { detail: "unavailable" } });
    await renderModal({ ...BASE_ACCOUNT, type: "schwab" });

    fireEvent.click(screen.getByRole("switch", { name: "Automatic Sync" }));
    await waitFor(() => expect(mockClientPost).toHaveBeenCalledTimes(1));
    expect(mockClientPost.mock.calls[0][0].body.properties).toBeNull();

    await waitFor(() => expect(screen.getByTestId("save-edit-account")).toBeEnabled());
    fireEvent.click(screen.getByTestId("save-edit-account"));
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1));
    expect(mockUpdate.mock.calls[0][0].body).not.toHaveProperty("properties");
  });

  it("blocks saving while the connection test runs", async () => {
    mockClientPost.mockReturnValue(new Promise(() => {}));
    await renderModal();
    fireEvent.click(screen.getByRole("switch", { name: "Automatic Sync" }));
    await waitFor(() => expect(screen.getByTestId("save-edit-account")).toBeDisabled());
  });
});
