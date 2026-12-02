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
import { GeneralSettings } from "@/components/settings/GeneralSettings";
import { useSettings, useUpdateSettings } from "@/hooks/useSettings";
import { useCurrentUser } from "@/hooks/useAuth";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { toast } from "react-hot-toast";
import "@testing-library/jest-dom";

const mockSetTheme = jest.fn();
jest.mock("@/hooks/useSettings");
jest.mock("@/hooks/useAuth", () => ({
  useCurrentUser: jest.fn(),
  useDeleteAccount: () => ({ mutate: jest.fn(), isPending: false, error: null, reset: jest.fn() }),
}));
jest.mock("next-themes", () => ({
  useTheme: () => ({ theme: "system", setTheme: mockSetTheme }),
}));
jest.mock("react-hot-toast", () => ({
  toast: {
    success: jest.fn(),
    error: jest.fn(),
  },
}));

const mockUseSettings = useSettings as jest.Mock;
const mockUseUpdateSettings = useUpdateSettings as jest.Mock;
const mockUseCurrentUser = useCurrentUser as jest.Mock;

describe("GeneralSettings", () => {
  let queryClient: QueryClient;
  let mockMutateAsync: jest.Mock;

  beforeEach(() => {
    queryClient = new QueryClient();
    mockMutateAsync = jest.fn().mockResolvedValue({});
    mockUseSettings.mockReturnValue({
      data: {
        chart_candles_before: 15,
        chart_candles_after: 5,
        chart_show_post_exit: true,
        chart_intervals: ["1h", "1d"],
        home_route: "/dashboard/trades",
      },
      isLoading: false,
    });
    mockUseUpdateSettings.mockReturnValue({
      mutateAsync: mockMutateAsync,
    });
    mockUseCurrentUser.mockReturnValue({ data: { username: "frank", provider: "local" } });
    jest.clearAllMocks();
  });

  function renderComponent() {
    return render(
      <QueryClientProvider client={queryClient}>
        <GeneralSettings />
      </QueryClientProvider>
    );
  }

  it("renders the Danger zone card as the last section and opens the delete dialog", () => {
    const { container } = renderComponent();

    const heading = screen.getByRole("heading", { name: "Danger zone" });
    const lastSection = container.firstElementChild?.lastElementChild;
    expect(lastSection).toContainElement(heading);
    expect(lastSection).toHaveTextContent("frank");
    expect(lastSection).toHaveTextContent("Password");

    fireEvent.click(screen.getByRole("button", { name: "Delete my account" }));
    expect(screen.getByRole("dialog", { name: "Delete your account?" })).toBeInTheDocument();
  });

  it("disables Delete my account until the current user is loaded", () => {
    mockUseCurrentUser.mockReturnValue({ data: undefined });
    renderComponent();
    expect(screen.getByRole("button", { name: "Delete my account" })).toBeDisabled();
  });

  it("formats OIDC and Google sign-in methods cleanly in Danger zone", () => {
    mockUseCurrentUser.mockReturnValue({ data: { username: "frank", provider: "oidc" } });
    const { rerender } = renderComponent();
    expect(screen.getByRole("heading", { name: "Danger zone" }).parentElement).toHaveTextContent("via OIDC.");

    mockUseCurrentUser.mockReturnValue({ data: { username: "frank", provider: "google" } });
    rerender(
      <QueryClientProvider client={queryClient}>
        <GeneralSettings />
      </QueryClientProvider>
    );
    expect(screen.getByRole("heading", { name: "Danger zone" }).parentElement).toHaveTextContent("via Google.");
  });

  it("renders saved values", () => {
    renderComponent();

    // Since labels aren't explicitly linked in the code, we find inputs by their default value.
    expect(screen.getByDisplayValue("15")).toBeInTheDocument();
    expect(screen.getByDisplayValue("5")).toBeInTheDocument();
    expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "true");
    expect(screen.getByDisplayValue("Trading Log")).toBeInTheDocument();
  });

  it("shows validation error on <= 0 input", async () => {
    renderComponent();

    const beforeInput = screen.getByDisplayValue("15");
    fireEvent.change(beforeInput, { target: { value: "0" } });

    const saveButton = screen.getByRole("button", { name: "Save Settings" });
    fireEvent.click(saveButton);

    expect(screen.getByText("Candles before entry must be a positive whole number")).toBeInTheDocument();
    expect(mockMutateAsync).not.toHaveBeenCalled();
  });

  it("calls useUpdateSettings on valid save", async () => {
    renderComponent();

    const beforeInput = screen.getByDisplayValue("15");
    fireEvent.change(beforeInput, { target: { value: "30" } });

    const saveButton = screen.getByRole("button", { name: "Save Settings" });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(mockMutateAsync).toHaveBeenCalledWith({
        chart_candles_before: 30,
        chart_candles_after: 5,
        chart_show_post_exit: true,
        chart_intervals: ["1h", "1d"],
        home_route: "/dashboard/trades",
        theme: "system",
      });
      expect(mockSetTheme).toHaveBeenCalledWith("system");
      expect(toast.success).toHaveBeenCalledWith("Settings saved successfully");
    });
  });

  it("defers theme switch and persistence until Save Settings is clicked", async () => {
    renderComponent();

    const lightButton = screen.getByRole("button", { name: "Light" });
    fireEvent.click(lightButton);

    // Selecting a theme option must not immediately apply or persist it
    expect(mockSetTheme).not.toHaveBeenCalled();
    expect(mockMutateAsync).not.toHaveBeenCalled();

    const saveButton = screen.getByRole("button", { name: "Save Settings" });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(mockMutateAsync).toHaveBeenCalledWith(
        expect.objectContaining({ theme: "light" })
      );
      expect(mockSetTheme).toHaveBeenCalledWith("light");
    });
  });
});
