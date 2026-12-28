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
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { ApiTokensSettings } from "@/components/settings/ApiTokensSettings";
import {
  useApiTokens,
  useCreateApiToken,
  useRevokeApiToken,
  useUpdateApiToken,
} from "@/hooks/useApiTokens";
import { useAllAccounts } from "@/hooks/useAccounts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "@testing-library/jest-dom";

jest.mock("@/hooks/useApiTokens");
jest.mock("@/hooks/useAccounts");

const mockUseApiTokens = useApiTokens as jest.Mock;
const mockUseCreateApiToken = useCreateApiToken as jest.Mock;
const mockUseRevokeApiToken = useRevokeApiToken as jest.Mock;
const mockUseUpdateApiToken = useUpdateApiToken as jest.Mock;
const mockUseAllAccounts = useAllAccounts as jest.Mock;

const READ_ONLY = ["trades:read", "checkins:read", "playbooks:read", "reports:read"];
const mockAccounts = [
  { id: "acc-1", name: "IBKR Main", portfolioName: "Options" },
  { id: "acc-2", name: "Schwab", portfolioName: "Stocks" },
];

const mockTokens = [
  {
    id: "tok-1",
    name: "Claude Desktop",
    created_at: "2026-01-01T00:00:00Z",
    expires_at: "2030-01-01T00:00:00Z",
    is_revoked: false,
    last_used_at: "2026-05-01T12:00:00Z",
    scopes: READ_ONLY,
    account_ids: ["acc-1", "acc-gone"],
  },
  {
    id: "tok-2",
    name: "Cursor Local",
    created_at: "2026-02-01T00:00:00Z",
    expires_at: "2026-03-01T00:00:00Z",
    is_revoked: false,
    last_used_at: null,
    scopes: ["reports:read", "import:run"],
    account_ids: null,
  },
  {
    id: "tok-3",
    name: "Old Integration",
    created_at: "2025-06-01T00:00:00Z",
    expires_at: "2030-01-01T00:00:00Z",
    is_revoked: true,
    last_used_at: "2025-10-01T00:00:00Z",
    scopes: ["reports:read"],
    account_ids: null,
  },
];

describe("ApiTokensSettings", () => {
  let queryClient: QueryClient;
  let mockRevokeAsync: jest.Mock;
  let mockCreateAsync: jest.Mock;
  let mockUpdateAsync: jest.Mock;

  beforeEach(() => {
    queryClient = new QueryClient();
    mockRevokeAsync = jest.fn().mockResolvedValue(undefined);
    mockCreateAsync = jest.fn();
    mockUpdateAsync = jest.fn().mockResolvedValue(undefined);

    mockUseApiTokens.mockReturnValue({
      data: mockTokens,
      isLoading: false,
      isError: false,
      error: null,
    });
    mockUseCreateApiToken.mockReturnValue({
      mutateAsync: mockCreateAsync,
      isPending: false,
    });
    mockUseUpdateApiToken.mockReturnValue({
      mutateAsync: mockUpdateAsync,
      isPending: false,
    });
    mockUseAllAccounts.mockReturnValue({ accounts: mockAccounts, isError: false });
    mockUseRevokeApiToken.mockReturnValue({
      mutateAsync: mockRevokeAsync,
    });

    jest.clearAllMocks();
  });

  function renderComponent() {
    return render(
      <QueryClientProvider client={queryClient}>
        <ApiTokensSettings />
      </QueryClientProvider>
    );
  }

  describe("rendering", () => {
    it("renders header and description", () => {
      renderComponent();
      expect(screen.getByText("API & Tokens")).toBeInTheDocument();
      expect(
        screen.getByText(/Generate personal access tokens for MCP integrations/)
      ).toBeInTheDocument();
      expect(screen.getByText("What can I do with MCP?")).toBeInTheDocument();
    });

    it("shows MCP examples when expanded", () => {
      renderComponent();
      fireEvent.click(screen.getByText("What can I do with MCP?"));
      expect(screen.getByText(/Performance discovery:/)).toBeInTheDocument();
      expect(screen.getByText("Learn more")).toBeInTheDocument();
    });

    it("renders Generate New Token button", () => {
      renderComponent();
      expect(screen.getByText("Generate New Token")).toBeInTheDocument();
    });

    it("renders token table with correct columns", () => {
      renderComponent();
      expect(screen.getByText("Name")).toBeInTheDocument();
      expect(screen.getByText("Access")).toBeInTheDocument();
      expect(screen.getByText("Created")).toBeInTheDocument();
      expect(screen.getByText("Expires")).toBeInTheDocument();
      expect(screen.getByText("Last Used")).toBeInTheDocument();
      expect(screen.getByText("Status")).toBeInTheDocument();
      expect(screen.getByText("Action")).toBeInTheDocument();
    });

    it("renders token names in the table", () => {
      renderComponent();
      expect(screen.getByText("Claude Desktop")).toBeInTheDocument();
      expect(screen.getByText("Cursor Local")).toBeInTheDocument();
      expect(screen.getByText("Old Integration")).toBeInTheDocument();
    });

    it("shows permissions and accounts of each token", () => {
      renderComponent();
      const row = (name: string) => screen.getByText(name).closest("tr");
      expect(row("Claude Desktop")).toHaveTextContent("Read only");
      expect(row("Claude Desktop")).toHaveTextContent("IBKR Main, Deleted account");
      expect(row("Cursor Local")).toHaveTextContent("Read reports, Start broker import");
      expect(row("Cursor Local")).toHaveTextContent("All accounts");
      expect(row("Old Integration")).toHaveTextContent("Reports only");
    });

    it("does not call an account deleted before the accounts are loaded", () => {
      mockUseAllAccounts.mockReturnValue({ accounts: undefined, isError: false });
      renderComponent();
      expect(screen.getByText("Claude Desktop").closest("tr")).toHaveTextContent("Selected accounts");
      fireEvent.click(screen.getByText("Edit"));
      expect(screen.getByText("Loading accounts...")).toBeInTheDocument();
      expect(screen.queryByText(/Deleted account/)).not.toBeInTheDocument();
    });

    it("offers Edit only for active tokens", () => {
      renderComponent();
      expect(screen.getAllByText("Edit")).toHaveLength(1);
    });

    it("renders Active status badge for active tokens", () => {
      renderComponent();
      const activeBadges = screen.getAllByText("Active");
      expect(activeBadges.length).toBe(1);
    });

    it("renders Expired status badge for expired tokens", () => {
      renderComponent();
      expect(screen.getByText("Expired")).toBeInTheDocument();
    });

    it("renders Revoked status badge for revoked tokens", () => {
      renderComponent();
      expect(screen.getByText("Revoked")).toBeInTheDocument();
    });

    it("renders Revoke button for active tokens", () => {
      renderComponent();
      expect(screen.getByText("Revoke")).toBeInTheDocument();
    });

    it("does not render Revoke button for expired tokens", () => {
      renderComponent();
      const revokeButtons = screen.getAllByText("Revoke");
      expect(revokeButtons.length).toBe(1);
      const dashSpans = screen.getAllByText("-");
      expect(dashSpans.length).toBe(3);
    });
  });

  describe("loading state", () => {
    it("shows spinner while tokens are loading", () => {
      mockUseApiTokens.mockReturnValue({
        data: undefined,
        isLoading: true,
        isError: false,
        error: null,
      });
      renderComponent();
      expect(screen.getByRole("status")).toBeInTheDocument();
    });
  });

  describe("error state", () => {
    it("shows error message on fetch failure", () => {
      mockUseApiTokens.mockReturnValue({
        data: undefined,
        isLoading: false,
        isError: true,
        error: new Error("Network error"),
      });
      renderComponent();
      expect(screen.getByText("Network error")).toBeInTheDocument();
    });
  });

  describe("empty state", () => {
    it("shows empty message when no tokens exist", () => {
      mockUseApiTokens.mockReturnValue({
        data: [],
        isLoading: false,
        isError: false,
        error: null,
      });
      renderComponent();
      expect(
        screen.getByText(/No tokens yet/)
      ).toBeInTheDocument();
    });
  });

  describe("creating a token", () => {
    it("opens modal when Generate New Token is clicked", () => {
      renderComponent();
      fireEvent.click(screen.getByText("Generate New Token"));
      expect(screen.getAllByText("Generate New Token")).toHaveLength(2);
      expect(screen.getByPlaceholderText("e.g. Claude Desktop")).toBeInTheDocument();
    });

    it("closes modal when Cancel is clicked", () => {
      renderComponent();
      fireEvent.click(screen.getByText("Generate New Token"));
      fireEvent.click(screen.getByText("Cancel"));
      expect(
        screen.queryByPlaceholderText("e.g. Claude Desktop")
      ).not.toBeInTheDocument();
    });

    it("shows validation error on empty name", async () => {
      renderComponent();
      fireEvent.click(screen.getByText("Generate New Token"));
      fireEvent.click(screen.getByText("Generate"));
      await waitFor(() => {
        expect(screen.getByText("Token name is required.")).toBeInTheDocument();
      });
    });

    it("submits and calls onCreated on success", async () => {
      const createdToken = {
        id: "tok-new",
        name: "New Client",
        created_at: "2026-05-02T00:00:00Z",
        expires_at: "2026-08-01T00:00:00Z",
        is_revoked: false,
        last_used_at: null,
        token: "pat_abc123",
      };
      mockCreateAsync.mockResolvedValue(createdToken);

      renderComponent();
      fireEvent.click(screen.getByText("Generate New Token"));

      const nameInput = screen.getByPlaceholderText("e.g. Claude Desktop");
      fireEvent.change(nameInput, { target: { value: "New Client" } });

      fireEvent.click(screen.getByText("Generate"));

      await waitFor(() => {
        expect(mockCreateAsync).toHaveBeenCalled();
      });
      expect(screen.getByText("Save this token now. You will not be able to see it again.")).toBeInTheDocument();
    });
  });

  describe("permissions and accounts of a new token", () => {
    const checkbox = (name: string) => screen.getByRole("checkbox", { name });

    async function generate() {
      fireEvent.change(screen.getByPlaceholderText("e.g. Claude Desktop"), {
        target: { value: "New Client" },
      });
      fireEvent.click(screen.getByText("Generate"));
      await waitFor(() => {
        expect(mockCreateAsync).toHaveBeenCalled();
      });
    }

    function expectPreset(name: string) {
      const presets = within(screen.getByRole("group", { name: "Permissions" }));
      expect(presets.queryAllByRole("button", { pressed: true }).map((item) => item.textContent)).toEqual(
        name === "Custom" ? [] : [name]
      );
      expect(presets.queryAllByText("Custom")).toHaveLength(name === "Custom" ? 1 : 0);
    }

    beforeEach(() => {
      mockCreateAsync.mockResolvedValue({ id: "tok-new", name: "New Client", token: "pat_abc123" });
      renderComponent();
      fireEvent.click(screen.getByText("Generate New Token"));
    });

    it("are read only for all accounts by default", async () => {
      expectPreset("Read only");
      expect(screen.getByRole("radio", { name: "All accounts" })).toBeChecked();
      await generate();
      expect(mockCreateAsync).toHaveBeenCalledWith(expect.objectContaining({ scopes: READ_ONLY, account_ids: null }));
    });

    it.each([
      ["Reports only", ["reports:read"]],
      [
        "Document trades",
        [
          "trades:read",
          "trades:document",
          "checkins:read",
          "checkins:write",
          "playbooks:read",
          "playbooks:write",
          "tags:write",
          "reports:read",
        ],
      ],
      [
        "Document and change trades",
        [
          "trades:read",
          "trades:document",
          "trades:edit",
          "checkins:read",
          "checkins:write",
          "playbooks:read",
          "playbooks:write",
          "tags:write",
          "reports:read",
        ],
      ],
    ])("are set by the preset %s", async (preset, scopes) => {
      fireEvent.click(screen.getByRole("button", { name: preset }));
      expectPreset(preset);
      expect(checkbox("Start broker import")).not.toBeChecked();
      await generate();
      expect(mockCreateAsync).toHaveBeenCalledWith(expect.objectContaining({ scopes }));
    });

    it("become custom when a single permission is ticked", async () => {
      fireEvent.click(screen.getByRole("button", { name: "Reports only" }));
      fireEvent.click(checkbox("Start broker import"));
      expectPreset("Custom");
      await generate();
      expect(mockCreateAsync).toHaveBeenCalledWith(expect.objectContaining({ scopes: ["reports:read", "import:run"] }));
    });

    it("tick and untick dependent permissions together", () => {
      fireEvent.click(screen.getByRole("button", { name: "Reports only" }));
      fireEvent.click(checkbox("Change trades"));
      expect(checkbox("Read trades")).toBeChecked();
      fireEvent.click(checkbox("Document trades"));
      fireEvent.click(checkbox("Read trades"));
      expect(checkbox("Change trades")).not.toBeChecked();
      expect(checkbox("Document trades")).not.toBeChecked();
      expectPreset("Reports only");
    });

    it("need at least one permission", async () => {
      fireEvent.click(screen.getByRole("button", { name: "Reports only" }));
      fireEvent.click(checkbox("Read reports"));
      fireEvent.change(screen.getByPlaceholderText("e.g. Claude Desktop"), { target: { value: "X" } });
      fireEvent.click(screen.getByText("Generate"));
      expect(await screen.findByText("Select at least one permission.")).toBeInTheDocument();
      expect(mockCreateAsync).not.toHaveBeenCalled();
    });

    it("can be limited to selected accounts, but not to none", async () => {
      fireEvent.click(screen.getByRole("radio", { name: "Selected accounts" }));
      fireEvent.change(screen.getByPlaceholderText("e.g. Claude Desktop"), { target: { value: "X" } });
      fireEvent.click(screen.getByText("Generate"));
      expect(await screen.findByText("Select at least one account.")).toBeInTheDocument();
      expect(mockCreateAsync).not.toHaveBeenCalled();

      fireEvent.click(checkbox("Schwab"));
      await generate();
      expect(mockCreateAsync).toHaveBeenCalledWith(expect.objectContaining({ account_ids: ["acc-2"] }));
    });

    it("say what an account limit does not cover", () => {
      expect(screen.getByText(/Check-ins, playbooks and tags .* are not limited/)).toBeInTheDocument();
    });
  });

  describe("editing a token", () => {
    const checkbox = (name: string) => screen.getByRole("checkbox", { name });

    beforeEach(() => {
      renderComponent();
      fireEvent.click(screen.getByText("Edit"));
    });

    it("starts with the stored values and offers no expiration", () => {
      expect(screen.getByLabelText("Name")).toHaveValue("Claude Desktop");
      expect(screen.queryByLabelText("Expiration")).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Read only" })).toHaveAttribute("aria-pressed", "true");
      expect(checkbox("IBKR Main")).toBeChecked();
      expect(checkbox("Schwab")).not.toBeChecked();
      expect(checkbox("Deleted account")).toBeChecked();
    });

    it("sends only the name when only the name was changed", async () => {
      fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Renamed" } });
      fireEvent.click(screen.getByText("Save"));
      await waitFor(() => {
        expect(mockUpdateAsync).toHaveBeenCalledWith({ id: "tok-1", changes: { name: "Renamed" } });
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      });
    });

    it("sends changed permissions and accounts and keeps the deleted account", async () => {
      fireEvent.click(checkbox("Change trades"));
      fireEvent.click(checkbox("Schwab"));
      fireEvent.click(screen.getByText("Save"));
      await waitFor(() => {
        expect(mockUpdateAsync).toHaveBeenCalledWith({
          id: "tok-1",
          changes: {
            scopes: ["trades:read", "trades:edit", "checkins:read", "playbooks:read", "reports:read"],
            account_ids: ["acc-1", "acc-gone", "acc-2"],
          },
        });
      });
    });

    it("removes the limit only when all accounts are chosen", async () => {
      fireEvent.click(screen.getByRole("radio", { name: "All accounts" }));
      fireEvent.click(screen.getByText("Save"));
      await waitFor(() => {
        expect(mockUpdateAsync).toHaveBeenCalledWith({ id: "tok-1", changes: { account_ids: null } });
      });
    });

    it("never takes over values from a dialog that was open before", async () => {
      // With the keyboard, "Edit" can be reached while the dialog for a new token is open.
      fireEvent.click(screen.getByText("Cancel"));
      fireEvent.click(screen.getByText("Generate New Token", { selector: "button" }));
      fireEvent.click(checkbox("Change trades"));
      fireEvent.click(screen.getByText("Edit"));

      expect(screen.getByLabelText("Name")).toHaveValue("Claude Desktop");
      expect(checkbox("Change trades")).not.toBeChecked();
      fireEvent.click(screen.getByText("Save"));
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      expect(mockUpdateAsync).not.toHaveBeenCalled();
    });

    it("sends nothing when nothing was changed", async () => {
      fireEvent.click(checkbox("Schwab"));
      fireEvent.click(checkbox("Schwab"));
      fireEvent.click(screen.getByText("Save"));
      await waitFor(() => {
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      });
      expect(mockUpdateAsync).not.toHaveBeenCalled();
    });

    it("stays open and shows the reason when saving is refused", async () => {
      mockUpdateAsync.mockRejectedValue({ detail: "The token is revoked or expired." });
      fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Renamed" } });
      fireEvent.click(screen.getByText("Save"));
      expect(await screen.findByRole("alert")).toHaveTextContent("The token is revoked or expired.");
      expect(screen.getByLabelText("Name")).toHaveValue("Renamed");
    });
  });

  describe("TokenDisplayModal", () => {
    it("shows token code and warning", async () => {
      const createdToken = {
        id: "tok-new",
        name: "New Client",
        created_at: "2026-05-02T00:00:00Z",
        expires_at: "2026-08-01T00:00:00Z",
        is_revoked: false,
        last_used_at: null,
        token: "pat_abc123",
      };
      mockCreateAsync.mockResolvedValue(createdToken);

      renderComponent();
      fireEvent.click(screen.getByText("Generate New Token"));

      const nameInput = screen.getByPlaceholderText("e.g. Claude Desktop");
      fireEvent.change(nameInput, { target: { value: "New Client" } });
      fireEvent.click(screen.getByText("Generate"));

      await waitFor(() => {
        expect(mockCreateAsync).toHaveBeenCalled();
      });
      expect(screen.getByText("pat_abc123")).toBeInTheDocument();
      expect(
        screen.getByText("Save this token now. You will not be able to see it again.")
      ).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Copy token" })).toBeInTheDocument();
      expect(screen.getByText("Close")).toBeInTheDocument();
      expect(screen.getByText(/"AUTH_HEADER": "Bearer pat_abc123"/)).toBeInTheDocument();
    });

    it("closes TokenDisplayModal when Close is clicked", async () => {
      const createdToken = {
        id: "tok-new",
        name: "New Client",
        created_at: "2026-05-02T00:00:00Z",
        expires_at: "2026-08-01T00:00:00Z",
        is_revoked: false,
        last_used_at: null,
        token: "pat_abc123",
      };
      mockCreateAsync.mockResolvedValue(createdToken);

      renderComponent();
      fireEvent.click(screen.getByText("Generate New Token"));
      fireEvent.change(screen.getByPlaceholderText("e.g. Claude Desktop"), {
        target: { value: "New Client" },
      });
      fireEvent.click(screen.getByText("Generate"));

      await waitFor(() => {
        expect(mockCreateAsync).toHaveBeenCalled();
      });
      expect(screen.getByText("pat_abc123")).toBeInTheDocument();

      fireEvent.click(screen.getByText("Close"));

      await waitFor(() => {
        expect(screen.queryByText("pat_abc123")).not.toBeInTheDocument();
      });
    });
  });

  describe("connecting a client", () => {
    const writeText = jest.fn().mockResolvedValue(undefined);

    beforeEach(() => {
      Object.assign(navigator, { clipboard: { writeText } });
      renderComponent();
      fireEvent.click(screen.getByText("How do I connect a client?"));
    });

    it("shows and copies a configuration with a placeholder for the token", async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copy claude_desktop_config.json" }));
      expect(await screen.findByText("Copied")).toBeInTheDocument();
      expect(JSON.parse(writeText.mock.calls[0][0]).mcpServers.tradesensei.env).toEqual({
        AUTH_HEADER: "Bearer <YOUR_TOKEN>",
      });
    });

    it("offers the values for other clients", () => {
      fireEvent.click(screen.getByRole("button", { name: "Claude connector" }));
      expect(screen.getByRole("button", { name: "Claude connector" })).toHaveAttribute("aria-pressed", "true");
      expect(screen.getByText("Bearer <YOUR_TOKEN>")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Claude Code" }));
      expect(screen.getByText(/^claude mcp add --transport http tradesensei/)).toBeInTheDocument();
    });
  });

  describe("token revocation", () => {
    it("calls revoke when Revoke button is clicked", async () => {
      window.confirm = jest.fn(() => true);

      renderComponent();
      fireEvent.click(screen.getByText("Revoke"));

      await waitFor(() => {
        expect(window.confirm).toHaveBeenCalledWith(
          'Revoke token "Claude Desktop"?'
        );
        expect(mockRevokeAsync).toHaveBeenCalledWith("tok-1");
      });
    });

    it("does not revoke when confirm is cancelled", async () => {
      window.confirm = jest.fn(() => false);

      renderComponent();
      fireEvent.click(screen.getByText("Revoke"));

      await waitFor(() => {
        expect(window.confirm).toHaveBeenCalled();
        expect(mockRevokeAsync).not.toHaveBeenCalled();
      });
    });
  });
});
