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
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useAllAccounts } from "@/hooks/useAccounts";
import { usePortfolios } from "@/hooks/usePortfolios";
import { client } from "@/lib/api/client.gen";

jest.mock("@/hooks/usePortfolios");
jest.mock("@/lib/api/client.gen", () => ({ client: { get: jest.fn() } }));

const mockUsePortfolios = usePortfolios as jest.Mock;
const mockGet = client.get as jest.Mock;

function renderAllAccounts() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  return renderHook(() => useAllAccounts(), { wrapper });
}

describe("useAllAccounts", () => {
  beforeEach(() => {
    mockUsePortfolios.mockReturnValue({
      portfolios: [
        { id: "p1", name: "Options" },
        { id: "p2", name: "Stocks" },
      ],
      isLoading: false,
      isError: false,
    });
  });

  it("returns the accounts of every portfolio", async () => {
    mockGet.mockImplementation(async ({ url }: { url: string }) => ({
      data: { data: { items: [{ id: url.includes("p1") ? "a1" : "a2", name: "Main", is_active: url.includes("p1") }] } },
    }));
    const { result } = renderAllAccounts();
    expect(result.current.accounts).toBeUndefined();
    await waitFor(() =>
      expect(result.current.accounts).toEqual([
        { id: "a1", name: "Main", portfolioName: "Options" },
        { id: "a2", name: "Main", portfolioName: "Stocks" },
      ])
    );
  });

  it("returns no partial list when one portfolio fails", async () => {
    mockGet.mockImplementation(async ({ url }: { url: string }) =>
      url.includes("p1") ? { data: { data: { items: [{ id: "a1", name: "Main" }] } } } : { error: new Error("failed") }
    );
    const { result } = renderAllAccounts();
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.accounts).toBeUndefined();
  });

  it("does not treat failed portfolios as no accounts", () => {
    mockUsePortfolios.mockReturnValue({ portfolios: [], isLoading: false, isError: true });
    expect(renderAllAccounts().result.current).toEqual({ accounts: undefined, isError: true });
  });
});
