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

"use client";

import { useApiTokens, useRevokeApiToken } from "@/hooks/useApiTokens";
import { useAllAccounts, type AccountOption } from "@/hooks/useAccounts";
import type { PatRead } from "@/lib/api";
import { CUSTOM_PRESET, presetName, sortPermissions, TOKEN_PERMISSIONS } from "@/lib/tokenPermissions";
import { Spinner } from "@/components/ui/Spinner";

function formatDate(value: string | null): string {
  if (!value) return "-";
  return new Date(value).toLocaleString();
}

function getStatus(token: PatRead): "Active" | "Expired" | "Revoked" {
  if (token.is_revoked) return "Revoked";
  if (token.expires_at && new Date(token.expires_at).getTime() < Date.now()) {
    return "Expired";
  }
  return "Active";
}

function describePermissions(token: PatRead): string {
  const preset = presetName(token.scopes);
  if (preset !== CUSTOM_PRESET) return preset;
  return sortPermissions(token.scopes)
    .map((permission) => TOKEN_PERMISSIONS[permission].label)
    .join(", ");
}

function describeAccounts(token: PatRead, accounts: AccountOption[] | undefined): string {
  if (!token.account_ids) return "All accounts";
  if (!accounts) return "Selected accounts";
  return token.account_ids
    .map((id) => accounts.find((account) => account.id === id)?.name ?? "Deleted account")
    .join(", ");
}

interface TokenListProps {
  onEdit: (token: PatRead) => void;
}

export function TokenList({ onEdit }: TokenListProps) {
  const { data: tokens, isLoading, isError, error } = useApiTokens();
  const { accounts } = useAllAccounts();
  const revokeMutation = useRevokeApiToken();

  const handleRevoke = async (token: PatRead) => {
    if (getStatus(token) !== "Active") return;
    const confirmed = window.confirm(`Revoke token "${token.name}"?`);
    if (!confirmed) return;
    await revokeMutation.mutateAsync(token.id);
  };

  if (isLoading) {
    return (
      <div className="flex h-36 items-center justify-center">
        <Spinner size="md" />
      </div>
    );
  }

  if (isError) {
    return <p className="text-sm text-danger">{error.message || "Failed to load tokens."}</p>;
  }

  if (!tokens?.length) {
    return (
      <div className="rounded-md border border-dashed border-border p-4 text-sm text-muted-foreground">
        No tokens yet. Generate your first token to connect MCP clients.
      </div>
    );
  }

  return (
    <div className="overflow-x-auto rounded-lg border border-border">
      <table className="min-w-full divide-y divide-border text-sm">
        <thead className="bg-card">
          <tr>
            <th className="px-3 py-2 text-left font-medium text-foreground">Name</th>
            <th className="px-3 py-2 text-left font-medium text-foreground">Access</th>
            <th className="px-3 py-2 text-left font-medium text-foreground">Created</th>
            <th className="px-3 py-2 text-left font-medium text-foreground">Expires</th>
            <th className="px-3 py-2 text-left font-medium text-foreground">Last Used</th>
            <th className="px-3 py-2 text-left font-medium text-foreground">Status</th>
            <th className="px-3 py-2 text-left font-medium text-foreground">Action</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border bg-background">
          {tokens.map((token) => {
            const status = getStatus(token);
            return (
              <tr key={token.id} className="wl-row">
                <td className="px-3 py-2 text-foreground">{token.name}</td>
                <td className="min-w-52 max-w-80 px-3 py-2">
                  <p className="text-foreground">{describePermissions(token)}</p>
                  <p className="text-xs text-muted-foreground">{describeAccounts(token, accounts)}</p>
                </td>
                <td className="px-3 py-2 text-muted-foreground font-mono">{formatDate(token.created_at)}</td>
                <td className="px-3 py-2 text-muted-foreground font-mono">{formatDate(token.expires_at)}</td>
                <td className="px-3 py-2 text-muted-foreground font-mono">{formatDate(token.last_used_at)}</td>
                <td className="px-3 py-2">
                  <span
                    className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                      status === "Active"
                        ? "badge-positive"
                        : status === "Expired"
                          ? "badge-caution"
                          : "badge-neutral"
                    }`}
                  >
                    {status}
                  </span>
                </td>
                <td className="px-3 py-2">
                  {status === "Active" ? (
                    <div className="flex gap-3">
                      <button
                        type="button"
                        onClick={() => onEdit(token)}
                        className="text-xs font-medium text-foreground hover:underline"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleRevoke(token)}
                        className="text-xs font-medium text-danger hover:underline"
                      >
                        Revoke
                      </button>
                    </div>
                  ) : (
                    <span className="text-xs text-muted-foreground">-</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
