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
import * as api from "@/lib/api/index";
import "@testing-library/jest-dom";

jest.mock("@/lib/api/client.gen", () => ({
  client: { post: jest.fn().mockResolvedValue({ data: {}, error: null }) },
}));
jest.mock("@/lib/api/index");
jest.mock("react-hot-toast", () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

const mockCreate = api.createAccountApiV1PortfoliosPortfolioIdAccountsPost as jest.Mock;

function renderModal() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <BrokerAccountCreateModal portfolioId="port-1" portfolioName="Day Trading" onClose={jest.fn()} />
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByTestId("broker-type-select"), { target: { value: "schwab" } });
  fireEvent.change(screen.getByTestId("account-name-input"), { target: { value: "Schwab Main" } });
}

describe("BrokerAccountCreateModal Schwab token source", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockCreate.mockResolvedValue({ data: { data: { id: "new-1" } }, error: null });
  });

  it("defaults to the local source with app key and secret", () => {
    renderModal();

    expect(screen.getByTestId("schwab-token-source-local")).toBeChecked();
    expect(screen.getByLabelText("App Key")).toBeInTheDocument();
    expect(screen.getByLabelText("App Secret")).toBeInTheDocument();
    expect(screen.queryByLabelText("Token Service URL")).not.toBeInTheDocument();
    expect(screen.getByTestId("schwab-token-source-hint")).toBeInTheDocument();
  });

  it("switches fields when the token service is selected", () => {
    renderModal();

    fireEvent.click(screen.getByTestId("schwab-token-source-remote"));

    expect(screen.getByLabelText("Token Service URL")).toHaveAccessibleDescription(/\/v1\/schwab\/apps\/<app_id>/);
    expect(screen.getByLabelText("Token Service API Key")).toBeInTheDocument();
    expect(screen.queryByLabelText("App Key")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("App Secret")).not.toBeInTheDocument();
  });

  it("creates a remote account with the source, URL and key", async () => {
    renderModal();

    fireEvent.click(screen.getByTestId("schwab-token-source-remote"));
    fireEvent.change(screen.getByLabelText("Token Service URL"), { target: { value: "https://tokens.example.com" } });
    fireEvent.change(screen.getByLabelText("Token Service API Key"), { target: { value: "fake-key" } });
    fireEvent.click(screen.getByTestId("submit-create-account"));

    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    const body = mockCreate.mock.calls[0][0].body;
    expect(body.type).toBe("schwab");
    expect(body.properties).toEqual({
      schwab_token_source: "remote",
      schwab_token_service_url: "https://tokens.example.com",
      schwab_token_service_api_key: "fake-key",
    });
  });

  it("creates a local account with the source and app credentials", async () => {
    renderModal();

    fireEvent.change(screen.getByLabelText("App Key"), { target: { value: "key-1" } });
    fireEvent.change(screen.getByLabelText("App Secret"), { target: { value: "secret-1" } });
    fireEvent.click(screen.getByTestId("submit-create-account"));

    await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    expect(mockCreate.mock.calls[0][0].body.properties).toEqual({
      schwab_token_source: "local",
      schwab_app_key: "key-1",
      schwab_app_secret: "secret-1",
    });
  });
});
