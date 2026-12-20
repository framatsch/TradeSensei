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
    post: jest.fn().mockResolvedValue({ data: {}, error: null }),
  },
}));
jest.mock("@/lib/api/index");
jest.mock("react-hot-toast", () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
jest.mock("@/components/settings/modals/SchwabConnectSection", () => ({
  SchwabConnectSection: () => <div data-testid="schwab-connect-section" />,
}));

const mockClientPost = client.post as jest.Mock;
const mockUpdate = api.updateAccountApiV1PortfoliosPortfolioIdAccountsAccountIdPatch as jest.Mock;
const mockCredentials = api.getAccountCredentialsApiV1PortfoliosPortfolioIdAccountsAccountIdCredentialsGet as jest.Mock;

const schwabAccount: Account = {
  id: "acct-s",
  user_id: "user-1",
  portfolio_id: "port-1",
  name: "Schwab Main",
  account_number: "123",
  type: "schwab",
  currency: "USD",
  is_active: true,
  has_api_keys: true,
  settings: { sync_days: 30, flex_from_date_preset: "ytd", flex_custom_from_date: null },
  created_at: "2024-01-01T00:00:00Z",
};

async function renderModal(properties: Record<string, string> = {}, queryClient: QueryClient = new QueryClient()) {
  mockCredentials.mockResolvedValue({ data: { data: { properties } }, error: null });
  const onClose = jest.fn();
  await act(async () => {
    render(
      <QueryClientProvider client={queryClient}>
        <BrokerAccountEditModal account={schwabAccount} onClose={onClose} />
      </QueryClientProvider>,
    );
  });
  return onClose;
}

describe("BrokerAccountEditModal Schwab token source", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockUpdate.mockResolvedValue({ data: { data: {} }, error: null });
    mockClientPost.mockResolvedValue({ data: {}, error: null });
  });

  it("shows app key and secret for the local source and no token service fields", async () => {
    await renderModal({ schwab_app_key: "key-1", schwab_app_secret: "secret-1" });

    expect(screen.getByTestId("schwab-token-source-local")).toBeChecked();
    expect(screen.getByLabelText("App Key")).toHaveValue("key-1");
    expect(screen.getByLabelText("App Secret")).toHaveValue("secret-1");
    expect(screen.queryByLabelText("Token Service URL")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Token Service API Key")).not.toBeInTheDocument();
  });

  it("switches to token service fields with the show/hide control and shows the warning hint", async () => {
    await renderModal({ schwab_app_key: "key-1" });

    fireEvent.click(screen.getByTestId("schwab-token-source-remote"));

    expect(screen.getByLabelText("Token Service URL")).toHaveAttribute("type", "password");
    expect(screen.getByLabelText("Token Service API Key")).toHaveAttribute("type", "password");
    expect(screen.queryByLabelText("App Key")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("toggle-credential-schwab_token_service_api_key"));
    expect(screen.getByLabelText("Token Service API Key")).toHaveAttribute("type", "text");
    expect(screen.getByTestId("schwab-token-source-hint")).toHaveTextContent(/revokes the token service/);
  });

  it("loads a stored remote account with the remote source selected", async () => {
    await renderModal({
      schwab_token_source: "remote",
      schwab_token_service_url: "https://tokens.example.com",
      schwab_token_service_api_key: "fake-key",
    });

    expect(screen.getByTestId("schwab-token-source-remote")).toBeChecked();
    expect(screen.getByLabelText("Token Service URL")).toHaveValue("https://tokens.example.com");
  });

  it("saves the remote source with URL and key only", async () => {
    await renderModal({ schwab_app_key: "key-1", schwab_app_secret: "secret-1" });

    fireEvent.click(screen.getByTestId("schwab-token-source-remote"));
    fireEvent.change(screen.getByLabelText("Token Service URL"), { target: { value: "https://tokens.example.com" } });
    fireEvent.change(screen.getByLabelText("Token Service API Key"), { target: { value: "fake-key" } });
    fireEvent.click(screen.getByTestId("save-edit-account"));

    await waitFor(() => expect(mockUpdate).toHaveBeenCalled());
    expect(mockUpdate.mock.calls[0][0].body.properties).toEqual({
      schwab_token_source: "remote",
      schwab_token_service_url: "https://tokens.example.com",
      schwab_token_service_api_key: "fake-key",
    });
  });

  it("invalidates the Schwab status after saving so the panel matches the new token source", async () => {
    const queryClient = new QueryClient();
    const invalidate = jest.spyOn(queryClient, "invalidateQueries");
    await renderModal({ schwab_app_key: "key-1", schwab_app_secret: "secret-1" }, queryClient);

    fireEvent.click(screen.getByTestId("save-edit-account"));

    await waitFor(() => expect(mockUpdate).toHaveBeenCalled());
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ["schwabStatus", "acct-s"] }));
  });

  it("saves the local source with app key and secret and always sends the source", async () => {
    await renderModal({ schwab_app_key: "key-1", schwab_app_secret: "secret-1" });

    fireEvent.click(screen.getByTestId("save-edit-account"));

    await waitFor(() => expect(mockUpdate).toHaveBeenCalled());
    expect(mockUpdate.mock.calls[0][0].body.properties).toEqual({
      schwab_token_source: "local",
      schwab_app_key: "key-1",
      schwab_app_secret: "secret-1",
    });
  });

  it("sends the token source with the connection test", async () => {
    await renderModal();

    fireEvent.click(screen.getByTestId("schwab-token-source-remote"));
    fireEvent.change(screen.getByLabelText("Token Service URL"), { target: { value: "https://tokens.example.com" } });
    fireEvent.change(screen.getByLabelText("Token Service API Key"), { target: { value: "fake-key" } });
    fireEvent.click(screen.getByTestId("edit-test-connection-button"));

    await waitFor(() => expect(mockClientPost).toHaveBeenCalled());
    expect(mockClientPost.mock.calls[0][0].body).toEqual({
      type: "schwab",
      properties: {
        schwab_token_source: "remote",
        schwab_token_service_url: "https://tokens.example.com",
        schwab_token_service_api_key: "fake-key",
      },
      account_id: "acct-s",
    });
  });

  it("shows the re-authorization message of a failed connection test", async () => {
    mockClientPost.mockResolvedValue({
      data: undefined,
      error: {
        detail: {
          code: "SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED",
          message: "Re-authorize Schwab at the token service.",
          authorization_id: null,
        },
      },
    });
    await renderModal({ schwab_token_source: "remote" });

    fireEvent.click(screen.getByTestId("edit-test-connection-button"));

    expect(await screen.findByTestId("edit-test-connection-error")).toHaveTextContent(
      "Re-authorize Schwab at the token service.",
    );
    expect(screen.queryByText(/Reconnect brokerage/i)).not.toBeInTheDocument();
  });
});
