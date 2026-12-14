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
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrokerAccountEditModal } from "@/components/settings/modals/BrokerAccountEditModal";
import * as sdk from "@/lib/api/sdk.gen";
import type { Account } from "@/lib/types";
import "@testing-library/jest-dom";

jest.mock("@/lib/api/client.gen", () => ({
  client: { post: jest.fn().mockResolvedValue({ data: {}, error: null }) },
}));
jest.mock("@/lib/api/sdk.gen", () => ({
  getAccountCredentialsApiV1PortfoliosPortfolioIdAccountsAccountIdCredentialsGet: jest.fn(),
  updateAccountApiV1PortfoliosPortfolioIdAccountsAccountIdPatch: jest.fn(),
  deleteAccountApiV1PortfoliosPortfolioIdAccountsAccountIdDelete: jest.fn(),
  listSnaptradeSubAccountsApiV1PortfoliosPortfolioIdAccountsSnaptradeSubAccountsPost: jest.fn(),
  createSnaptradePortalUrlApiV1PortfoliosPortfolioIdAccountsSnaptradePortalUrlPost: jest.fn(),
  linkSnaptradeAccountApiV1PortfoliosPortfolioIdAccountsAccountIdSnaptradeLinkPut: jest.fn(),
  unlinkSnaptradeAccountApiV1PortfoliosPortfolioIdAccountsAccountIdSnaptradeLinkDelete: jest.fn(),
}));
jest.mock("@/hooks/useAccounts", () => ({
  useClearAccountTrades: () => ({ mutate: jest.fn(), isPending: false }),
}));
jest.mock("react-hot-toast", () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

const getCredentials = sdk.getAccountCredentialsApiV1PortfoliosPortfolioIdAccountsAccountIdCredentialsGet as jest.Mock;
const updateAccount = sdk.updateAccountApiV1PortfoliosPortfolioIdAccountsAccountIdPatch as jest.Mock;
const listSubs = sdk.listSnaptradeSubAccountsApiV1PortfoliosPortfolioIdAccountsSnaptradeSubAccountsPost as jest.Mock;
const portal = sdk.createSnaptradePortalUrlApiV1PortfoliosPortfolioIdAccountsSnaptradePortalUrlPost as jest.Mock;
const unlink = sdk.unlinkSnaptradeAccountApiV1PortfoliosPortfolioIdAccountsAccountIdSnaptradeLinkDelete as jest.Mock;

const ACCOUNT: Account = {
  id: "acct-1",
  user_id: "user-1",
  portfolio_id: "port-1",
  name: "ST Main",
  account_number: "XXXX1234",
  type: "snaptrade",
  currency: "USD",
  is_active: true,
  has_api_keys: true,
  settings: { sync_days: 30, flex_from_date_preset: "ytd", flex_custom_from_date: null },
  snaptrade_link: { snaptrade_account_id: "sub-1", authorization_id: "auth-1", institution_name: "Schwab" },
  created_at: "2024-01-01T00:00:00Z",
};

function renderModal(account: Account = ACCOUNT) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <BrokerAccountEditModal account={account} onClose={jest.fn()} />
    </QueryClientProvider>,
  );
}

describe("BrokerAccountEditModal — SnapTrade", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    getCredentials.mockResolvedValue({
      data: { data: { properties: { snaptrade_client_id: "cid" }, stored_write_only_keys: ["snaptrade_consumer_key"] } },
      error: null,
    });
    listSubs.mockResolvedValue({
      data: { data: [{ snaptrade_account_id: "sub-1", authorization_disabled: false, linked_account_id: "acct-1" }] },
      error: null,
    });
    updateAccount.mockResolvedValue({ data: { data: {} }, error: null });
  });

  it("never prefills the consumer key and marks it as stored", async () => {
    renderModal();

    const consumerKey = await screen.findByTestId("credential-snaptrade_consumer_key");
    await waitFor(() => expect(consumerKey).toHaveAttribute("placeholder", "stored"));
    expect(consumerKey).toHaveValue("");
    await waitFor(() => expect(screen.getByTestId("credential-snaptrade_client_id")).toHaveValue("cid"));
    expect(screen.queryByTestId("edit-account-number-input")).not.toBeInTheDocument();
  });

  it("omits account_number and blank credentials from the PATCH payload", async () => {
    renderModal();
    await waitFor(() => expect(screen.getByTestId("credential-snaptrade_client_id")).toHaveValue("cid"));

    fireEvent.submit(screen.getByTestId("edit-account-name-input").closest("form") as HTMLFormElement);

    await waitFor(() => expect(updateAccount).toHaveBeenCalledTimes(1));
    const body = updateAccount.mock.calls[0][0].body;
    expect(body).not.toHaveProperty("account_number");
    expect(body.properties).toEqual({ snaptrade_client_id: "cid" });
  });

  it("fetches live status on mount and shows an active connection", async () => {
    renderModal();

    expect(await screen.findByText("Connection active")).toBeInTheDocument();
    expect(listSubs.mock.calls[0][0]).toMatchObject({ path: { portfolio_id: "port-1" }, body: { account_id: "acct-1" } });
    expect(screen.getByTestId("snaptrade-link-institution")).toHaveTextContent("Schwab");
  });

  it("falls back to 'Status unavailable' without blocking the modal and allows a manual refresh", async () => {
    listSubs.mockResolvedValueOnce({ data: undefined, error: { detail: "rate limited" } });
    renderModal();

    expect(await screen.findByText(/Status unavailable/)).toBeInTheDocument();
    expect(screen.getByTestId("edit-account-name-input")).toBeEnabled();

    fireEvent.click(screen.getByTestId("snaptrade-status-refresh"));
    expect(await screen.findByText("Connection active")).toBeInTheDocument();
  });

  it("reconnects in a new tab with the stored authorization id", async () => {
    portal.mockResolvedValue({ data: { data: { redirect_uri: "https://portal.example/r" } }, error: null });
    const openSpy = jest.spyOn(window, "open").mockImplementation(() => null);
    renderModal();

    fireEvent.click(await screen.findByTestId("snaptrade-reconnect"));

    await waitFor(() => expect(openSpy).toHaveBeenCalledWith("https://portal.example/r", "_blank", "noopener,noreferrer"));
    expect(portal.mock.calls[0][0].body).toEqual({ account_id: "acct-1", reconnect_authorization_id: "auth-1" });
    openSpy.mockRestore();
  });

  it("unlinks and tells the user that trades and journal stay intact", async () => {
    unlink.mockResolvedValue({ data: { data: {} }, error: null });
    renderModal();

    expect(screen.getByText(/keeps your trades and journal entries/)).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("snaptrade-unlink"));

    await waitFor(() => expect(unlink).toHaveBeenCalledTimes(1));
    expect(unlink.mock.calls[0][0]).toMatchObject({ path: { portfolio_id: "port-1", account_id: "acct-1" } });
  });
});
