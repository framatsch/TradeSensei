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
import { BrokerAccountCreateModal } from "@/components/settings/modals/BrokerAccountCreateModal";
import * as sdk from "@/lib/api/sdk.gen";
import "@testing-library/jest-dom";

jest.mock("@/lib/api/client.gen", () => ({
  client: { post: jest.fn().mockResolvedValue({ data: {}, error: null }) },
}));
jest.mock("@/lib/api/sdk.gen", () => ({
  createAccountApiV1PortfoliosPortfolioIdAccountsPost: jest.fn(),
  listSnaptradeCredentialSourcesApiV1PortfoliosPortfolioIdAccountsSnaptradeCredentialSourcesGet: jest.fn(),
  listSnaptradeSubAccountsApiV1PortfoliosPortfolioIdAccountsSnaptradeSubAccountsPost: jest.fn(),
  createSnaptradePortalUrlApiV1PortfoliosPortfolioIdAccountsSnaptradePortalUrlPost: jest.fn(),
  linkSnaptradeAccountApiV1PortfoliosPortfolioIdAccountsAccountIdSnaptradeLinkPut: jest.fn(),
  unlinkSnaptradeAccountApiV1PortfoliosPortfolioIdAccountsAccountIdSnaptradeLinkDelete: jest.fn(),
}));
jest.mock("react-hot-toast", () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

const listSources = sdk.listSnaptradeCredentialSourcesApiV1PortfoliosPortfolioIdAccountsSnaptradeCredentialSourcesGet as jest.Mock;
const listSubs = sdk.listSnaptradeSubAccountsApiV1PortfoliosPortfolioIdAccountsSnaptradeSubAccountsPost as jest.Mock;
const linkAccount = sdk.linkSnaptradeAccountApiV1PortfoliosPortfolioIdAccountsAccountIdSnaptradeLinkPut as jest.Mock;
const createAccount = sdk.createAccountApiV1PortfoliosPortfolioIdAccountsPost as jest.Mock;

const SOURCE = {
  account_id: "src-1",
  account_name: "ST Main",
  portfolio_id: "port-2",
  portfolio_name: "Other",
  client_id: "cid-1",
  is_active: true,
};
const SUBS = [
  { snaptrade_account_id: "sub-1", institution_name: "Schwab", name: "Brokerage", number_masked: "****1234", linked_account_id: null },
  { snaptrade_account_id: "sub-2", institution_name: "IBKR", name: "Margin", number_masked: "****9876", linked_account_id: "x", linked_account_name: "Taken", linked_portfolio_name: "Other" },
];

function renderModal() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <BrokerAccountCreateModal portfolioId="port-1" portfolioName="Day Trading" onClose={jest.fn()} />
    </QueryClientProvider>,
  );
}

async function pickSnapTrade() {
  fireEvent.change(screen.getByTestId("account-name-input"), { target: { value: "My ST" } });
  fireEvent.change(screen.getByTestId("broker-type-select"), { target: { value: "snaptrade" } });
}

describe("BrokerAccountCreateModal — SnapTrade", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    listSources.mockResolvedValue({ data: { data: [] }, error: null });
    createAccount.mockResolvedValue({ data: { data: { id: "acc-new" } }, error: null });
    listSubs.mockResolvedValue({ data: { data: SUBS }, error: null });
    linkAccount.mockResolvedValue({ data: { data: { id: "acc-new" } }, error: null });
  });

  it("creates an unlinked account with manual keys and no account number", async () => {
    renderModal();
    await pickSnapTrade();
    expect(screen.queryByTestId("account-number-input")).not.toBeInTheDocument();
    expect(screen.getByTestId("snaptrade-personal-key-hint")).toBeInTheDocument();

    fireEvent.change(screen.getByTestId("credential-snaptrade_client_id"), { target: { value: "cid" } });
    fireEvent.change(screen.getByTestId("credential-snaptrade_consumer_key"), { target: { value: "secret" } });
    fireEvent.click(screen.getByTestId("submit-create-account"));

    await waitFor(() => expect(createAccount).toHaveBeenCalledTimes(1));
    const body = createAccount.mock.calls[0][0].body;
    expect(body).toMatchObject({
      type: "snaptrade",
      properties: { snaptrade_client_id: "cid", snaptrade_consumer_key: "secret" },
    });
    expect(body.account_number).toBeUndefined();
    expect(body.copy_credentials_from_account_id).toBeUndefined();
    expect(linkAccount).not.toHaveBeenCalled();
  });

  it("reuses a stored key: loads sub-accounts via account_id and submits copy_credentials_from_account_id", async () => {
    listSources.mockResolvedValue({ data: { data: [SOURCE] }, error: null });
    renderModal();
    await pickSnapTrade();

    const select = await screen.findByTestId("snaptrade-source-select");
    expect(select).toHaveTextContent("ST Main (Other) — cid-1");
    expect(screen.queryByTestId("credential-snaptrade_consumer_key")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("snaptrade-load-sub-accounts"));
    await waitFor(() => expect(listSubs).toHaveBeenCalled());
    expect(listSubs.mock.calls[0][0]).toMatchObject({ path: { portfolio_id: "port-2" }, body: { account_id: "src-1" } });

    const picker = await screen.findByTestId("snaptrade-sub-account-select");
    expect(screen.getByRole("option", { name: /linked to Taken \(Other\)/ })).toBeDisabled();
    fireEvent.change(picker, { target: { value: "sub-1" } });
    fireEvent.click(screen.getByTestId("submit-create-account"));

    await waitFor(() => expect(linkAccount).toHaveBeenCalledTimes(1));
    const body = createAccount.mock.calls[0][0].body;
    expect(body.copy_credentials_from_account_id).toBe("src-1");
    expect(body.properties).toBeNull();
    expect(linkAccount.mock.calls[0][0]).toMatchObject({
      path: { portfolio_id: "port-1", account_id: "acc-new" },
      body: { snaptrade_account_id: "sub-1" },
    });
  });

  it("switching back to manual entry shows the key inputs and clears loaded sub-accounts", async () => {
    listSources.mockResolvedValue({ data: { data: [SOURCE] }, error: null });
    renderModal();
    await pickSnapTrade();
    await screen.findByTestId("snaptrade-source-select");
    fireEvent.click(screen.getByTestId("snaptrade-load-sub-accounts"));
    await screen.findByTestId("snaptrade-sub-account-select");

    fireEvent.click(screen.getByTestId("snaptrade-mode-manual"));

    expect(screen.getByTestId("credential-snaptrade_consumer_key")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId("snaptrade-sub-account-select")).not.toBeInTheDocument());
  });

  it("retries only the link after a partial failure and locks the credential controls", async () => {
    linkAccount.mockResolvedValueOnce({ data: undefined, error: { detail: "already linked" } });
    renderModal();
    await pickSnapTrade();
    fireEvent.change(screen.getByTestId("credential-snaptrade_client_id"), { target: { value: "cid" } });
    fireEvent.change(screen.getByTestId("credential-snaptrade_consumer_key"), { target: { value: "secret" } });
    fireEvent.click(screen.getByTestId("snaptrade-load-sub-accounts"));
    fireEvent.change(await screen.findByTestId("snaptrade-sub-account-select"), { target: { value: "sub-1" } });

    fireEvent.click(screen.getByTestId("submit-create-account"));
    expect(await screen.findByTestId("create-account-error")).toHaveTextContent("already linked");
    expect(screen.getByTestId("credential-snaptrade_consumer_key")).toBeDisabled();
    expect(screen.getByTestId("broker-type-select")).toBeDisabled();
    expect(screen.getByTestId("snaptrade-sub-account-select")).toBeEnabled();
    expect(screen.getByTestId("snaptrade-load-sub-accounts")).toBeEnabled();

    fireEvent.click(screen.getByTestId("submit-create-account"));
    await waitFor(() => expect(linkAccount).toHaveBeenCalledTimes(2));
    expect(createAccount).toHaveBeenCalledTimes(1);
  });
});
