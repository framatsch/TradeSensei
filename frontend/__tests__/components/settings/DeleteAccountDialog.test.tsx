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

import React, { useState } from "react";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "@testing-library/jest-dom";
import { DeleteAccountDialog } from "@/components/settings/DeleteAccountDialog";
import { deleteMeApiV1UsersMeDelete } from "@/lib/api/index";
import { useAuthStore } from "@/stores/authStore";

const mockReplace = jest.fn();
jest.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockReplace, push: jest.fn() }),
}));
jest.mock("@/lib/api/index", () => ({ deleteMeApiV1UsersMeDelete: jest.fn() }));
jest.mock("@/lib/apiInterceptors", () => ({ resetInterceptors: jest.fn() }));

const mockDelete = deleteMeApiV1UsersMeDelete as jest.Mock;

function apiResult(status: number, error?: unknown) {
  return { error, response: { ok: status >= 200 && status < 300, status } };
}

describe("DeleteAccountDialog", () => {
  let queryClient: QueryClient;
  const onClose = jest.fn();

  beforeEach(() => {
    jest.clearAllMocks();
    queryClient = new QueryClient();
    useAuthStore.setState({ token: "jwt", user: null });
  });

  function renderDialog(provider = "local", username = "frank", handleClose = onClose) {
    return render(
      <QueryClientProvider client={queryClient}>
        <DeleteAccountDialog username={username} provider={provider} onClose={handleClose} />
      </QueryClientProvider>,
    );
  }

  const submitButton = () => screen.getByRole("button", { name: /permanently delete account|deleting/i });

  it("local mode asks for the password, focuses it and gates the button", () => {
    renderDialog("local");

    const dialog = screen.getByRole("dialog", { name: "Delete your account?" });
    expect(dialog).toBeInTheDocument();
    const input = screen.getByLabelText("Current password");
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveAttribute("autocomplete", "current-password");
    expect(input).toHaveFocus();
    expect(submitButton()).toBeDisabled();

    fireEvent.change(input, { target: { value: "secret" } });
    expect(submitButton()).toBeEnabled();
  });

  it("local mode sends the password", async () => {
    mockDelete.mockResolvedValue(apiResult(204));
    renderDialog("local");

    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "secret" } });
    fireEvent.click(submitButton());

    await waitFor(() => expect(mockDelete).toHaveBeenCalledWith({ body: { password: "secret" } }));
  });

  it("OAuth mode enables the button only on the exact username", async () => {
    mockDelete.mockResolvedValue(apiResult(204));
    renderDialog("google", "frank");

    const input = screen.getByLabelText(/type frank to confirm/i);
    expect(input).toHaveAttribute("type", "text");
    expect(input).toHaveAttribute("autocomplete", "off");

    fireEvent.change(input, { target: { value: "fran" } });
    expect(submitButton()).toBeDisabled();
    fireEvent.change(input, { target: { value: "Frank" } });
    expect(submitButton()).toBeDisabled();
    fireEvent.change(input, { target: { value: "frank" } });
    expect(submitButton()).toBeEnabled();

    fireEvent.click(submitButton());
    await waitFor(() => expect(mockDelete).toHaveBeenCalledWith({ body: { confirm: "frank" } }));
  });

  it("shows a pending state and ignores Escape while the request runs", async () => {
    let resolve!: (value: unknown) => void;
    mockDelete.mockReturnValue(new Promise((r) => (resolve = r)));
    renderDialog("local");

    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "secret" } });
    fireEvent.click(submitButton());

    await waitFor(() => expect(screen.getByRole("button", { name: "Deleting..." })).toBeDisabled());
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();

    await act(async () => resolve(apiResult(204)));
  });

  it("keeps the dialog open and shows 'Incorrect password.' on 403", async () => {
    mockDelete.mockResolvedValue(apiResult(403, { detail: { code: "INVALID_CREDENTIALS" } }));
    renderDialog("local");

    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "wrong" } });
    fireEvent.click(submitButton());

    expect(await screen.findByRole("alert")).toHaveTextContent("Incorrect password.");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(mockReplace).not.toHaveBeenCalled();
    expect(useAuthStore.getState().token).toBe("jwt");
  });

  it("shows the mismatch message on 422", async () => {
    mockDelete.mockResolvedValue(apiResult(422, { detail: { code: "CONFIRMATION_MISMATCH" } }));
    renderDialog("google", "frank");

    fireEvent.change(screen.getByLabelText(/type frank to confirm/i), { target: { value: "frank" } });
    fireEvent.click(submitButton());

    expect(await screen.findByRole("alert")).toHaveTextContent("Confirmation does not match your username.");
  });

  it("shows extracted validation detail for non-confirmation 422 errors in local mode", async () => {
    mockDelete.mockResolvedValue(apiResult(422, { detail: [{ msg: "String should have at most 1024 characters" }] }));
    renderDialog("local");

    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "secret" } });
    fireEvent.click(submitButton());

    expect(await screen.findByRole("alert")).toHaveTextContent("String should have at most 1024 characters");
  });

  it("clears the error when the user edits the input", async () => {
    mockDelete.mockResolvedValue(apiResult(403));
    renderDialog("local");

    const input = screen.getByLabelText("Current password");
    fireEvent.change(input, { target: { value: "wrong" } });
    fireEvent.click(submitButton());
    await screen.findByRole("alert");

    fireEvent.change(input, { target: { value: "wrong2" } });
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });

  it("Escape and Cancel close the dialog when idle", () => {
    renderDialog("local");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("discards the typed input when closed and reopened", () => {
    function Host() {
      const [open, setOpen] = useState(true);
      return (
        <QueryClientProvider client={queryClient}>
          <button onClick={() => setOpen(true)}>reopen</button>
          {open && <DeleteAccountDialog username="frank" provider="local" onClose={() => setOpen(false)} />}
        </QueryClientProvider>
      );
    }
    render(<Host />);

    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "typed" } });
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    fireEvent.click(screen.getByText("reopen"));
    expect(screen.getByLabelText("Current password")).toHaveValue("");
  });

  it("on success clears the session and the query cache and redirects to /login?deleted=1", async () => {
    mockDelete.mockResolvedValue(apiResult(204));
    queryClient.setQueryData(["currentUser"], { id: "1" });
    renderDialog("local");

    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "secret" } });
    fireEvent.click(submitButton());

    await waitFor(() => expect(mockReplace).toHaveBeenCalledWith("/login?deleted=1"));
    expect(useAuthStore.getState().token).toBeNull();
    // The dashboard guard reads this, otherwise it would redirect to a bare /login.
    expect(useAuthStore.getState().postLogoutPath).toBe("/login?deleted=1");
    expect(queryClient.getQueryData(["currentUser"])).toBeUndefined();
  });
});
