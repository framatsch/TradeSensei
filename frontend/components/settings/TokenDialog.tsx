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

import { useId, useState } from "react";
import type { PatGenerateResponse, PatRead, PatUpdateRequest, TokenPermission } from "@/lib/api";
import { extractApiError } from "@/lib/apiErrors";
import {
  CUSTOM_PRESET,
  PERMISSION_AREAS,
  PERMISSION_PRESETS,
  presetName,
  sortPermissions,
  TOKEN_PERMISSIONS,
  togglePermission,
} from "@/lib/tokenPermissions";
import { useAllAccounts, type AccountOption } from "@/hooks/useAccounts";
import { useCreateApiToken, useUpdateApiToken } from "@/hooks/useApiTokens";

type ExpirationOption = "30" | "90" | "365" | "none";

interface TokenDialogProps {
  /** The token to edit, or undefined to create one. */
  token?: PatRead;
  onClose: () => void;
  onCreated: (token: PatGenerateResponse) => void;
}

const FIELD_CLASS =
  "w-full rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary";
const DELETED_ACCOUNT = "Deleted account";

function buildExpiresAt(option: ExpirationOption): string | null {
  if (option === "none") return null;
  const days = Number.parseInt(option, 10);
  return new Date(Date.now() + days * 24 * 60 * 60 * 1000).toISOString();
}

function sameItems(first: string[] | null, second: string[] | null): boolean {
  return first === null || second === null
    ? first === second
    : first.length === second.length && first.every((item) => second.includes(item));
}

export function TokenDialog({ token, onClose, onCreated }: TokenDialogProps) {
  const uid = useId();
  const [name, setName] = useState(token?.name ?? "");
  const [expiration, setExpiration] = useState<ExpirationOption>("90");
  const [permissions, setPermissions] = useState<TokenPermission[]>(token?.scopes ?? PERMISSION_PRESETS[0].permissions);
  const [isLimited, setIsLimited] = useState(!!token?.account_ids);
  const [accountIds, setAccountIds] = useState<string[]>(token?.account_ids ?? []);
  const [error, setError] = useState<string | null>(null);
  const { accounts, isError: accountsFailed } = useAllAccounts();
  const createMutation = useCreateApiToken();
  const updateMutation = useUpdateApiToken();
  const isPending = createMutation.isPending || updateMutation.isPending;

  const deletedAccounts: AccountOption[] = accounts
    ? (token?.account_ids ?? [])
        .filter((id) => !accounts.some((account) => account.id === id))
        .map((id) => ({ id, name: DELETED_ACCOUNT, portfolioName: "" }))
    : [];

  const toggleAccount = (id: string) =>
    setAccountIds((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedName = name.trim();
    if (!trimmedName) return setError("Token name is required.");
    if (!permissions.length) return setError("Select at least one permission.");
    if (isLimited && !accountIds.length) return setError("Select at least one account.");

    setError(null);
    const limit = isLimited ? accountIds : null;
    try {
      if (token) {
        // Only what was changed here, so that nothing else is set back to an older state.
        const changes: PatUpdateRequest = {
          ...(trimmedName !== token.name && { name: trimmedName }),
          ...(!sameItems(permissions, token.scopes) && { scopes: permissions }),
          ...(!sameItems(limit, token.account_ids) && { account_ids: limit }),
        };
        if (Object.keys(changes).length) await updateMutation.mutateAsync({ id: token.id, changes });
      } else {
        onCreated(
          await createMutation.mutateAsync({
            name: trimmedName,
            expires_at: buildExpiresAt(expiration),
            scopes: sortPermissions(permissions),
            account_ids: limit,
          })
        );
      }
      onClose();
    } catch (err) {
      setError(extractApiError(err, token ? "Failed to save token." : "Failed to generate token."));
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${uid}-title`}
        className="panel-float flex max-h-full w-full max-w-4xl flex-col"
      >
        <form onSubmit={handleSubmit} className="flex min-h-0 flex-1 flex-col">
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 sm:px-6 sm:pt-5">
            <div className="grid gap-4 md:grid-cols-2 md:gap-8">
              <div>
                <h3 id={`${uid}-title`} className="text-lg font-semibold text-foreground">
                  {token ? "Edit Token" : "Generate New Token"}
                </h3>
                <p className="mt-1 text-sm text-muted-foreground">
                  {token
                    ? "Changes apply from the next request. The token value and its expiration stay the same."
                    : "Create a personal access token for MCP clients."}
                </p>
              </div>
              <div className="flex flex-col gap-4 sm:flex-row">
                <div className="min-w-0 flex-1">
                  <label className="mb-1 block text-sm font-medium text-foreground" htmlFor={`${uid}-name`}>
                    Name
                  </label>
                  <input
                    id={`${uid}-name`}
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="e.g. Claude Desktop"
                    className={FIELD_CLASS}
                  />
                </div>
                {!token && (
                  <div className="sm:w-40">
                    <label className="mb-1 block text-sm font-medium text-foreground" htmlFor={`${uid}-expiration`}>
                      Expiration
                    </label>
                    <select
                      id={`${uid}-expiration`}
                      value={expiration}
                      onChange={(e) => setExpiration(e.target.value as ExpirationOption)}
                      className={FIELD_CLASS}
                    >
                      <option value="30">30 days</option>
                      <option value="90">90 days</option>
                      <option value="365">1 year</option>
                      <option value="none">No expiration</option>
                    </select>
                  </div>
                )}
              </div>
            </div>

            <fieldset>
              <legend className="mb-2 text-sm font-medium text-foreground">Permissions</legend>
              <PresetButtons permissions={permissions} onSelect={setPermissions} />
              <div className="mt-3 grid gap-x-6 gap-y-4 sm:grid-cols-2 md:grid-flow-col md:grid-cols-3 md:grid-rows-2">
                {PERMISSION_AREAS.map((area) => (
                  <div
                    key={area.name}
                    role="group"
                    aria-label={area.name}
                    className={`space-y-2 ${area.isFullColumn ? "md:row-span-2" : ""}`}
                  >
                    <p className="text-xs font-semibold text-muted-foreground">{area.name}</p>
                    {area.permissions.map((permission) => (
                      <CheckboxRow
                        key={permission}
                        label={TOKEN_PERMISSIONS[permission].label}
                        hint={TOKEN_PERMISSIONS[permission].hint}
                        checked={permissions.includes(permission)}
                        onChange={() => setPermissions((current) => togglePermission(current, permission))}
                      />
                    ))}
                  </div>
                ))}
              </div>
            </fieldset>

            <fieldset>
              <legend className="mb-2 text-sm font-medium text-foreground">Accounts</legend>
              <div className="flex flex-wrap gap-x-5 gap-y-2">
                {[false, true].map((limited) => (
                  <label key={String(limited)} className="flex cursor-pointer items-center gap-2 text-sm text-foreground">
                    <input
                      type="radio"
                      name={`${uid}-accounts`}
                      checked={isLimited === limited}
                      onChange={() => setIsLimited(limited)}
                      className="accent-primary"
                    />
                    {limited ? "Selected accounts" : "All accounts"}
                  </label>
                ))}
              </div>
              {isLimited && (
                <div className="mt-3 space-y-2">
                  {accountsFailed ? (
                    <p className="text-sm text-danger">Failed to load accounts.</p>
                  ) : !accounts ? (
                    <p className="text-sm text-muted-foreground">Loading accounts...</p>
                  ) : (
                    <div className="grid gap-x-6 gap-y-2 rounded-md border border-border p-3 sm:grid-cols-2 md:grid-cols-4">
                      {[...accounts, ...deletedAccounts].map((account) => (
                        <CheckboxRow
                          key={account.id}
                          label={account.name}
                          hint={account.portfolioName}
                          checked={accountIds.includes(account.id)}
                          onChange={() => toggleAccount(account.id)}
                        />
                      ))}
                    </div>
                  )}
                </div>
              )}
              <p className="mt-2 text-xs text-muted-foreground">
                The limit covers trades, reports and imports. Check-ins, playbooks and tags do not belong to an account
                and are not limited.
              </p>
            </fieldset>
          </div>

          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border px-4 py-3 sm:px-6">
            {error && (
              <p role="alert" className="w-full text-sm text-danger">
                {error}
              </p>
            )}
            <button type="button" onClick={onClose} className="btn-secondary px-3 py-2">
              Cancel
            </button>
            <button
              type="submit"
              disabled={isPending}
              className="btn-primary px-3 py-2 disabled:opacity-50"
            >
              {token ? (isPending ? "Saving..." : "Save") : isPending ? "Generating..." : "Generate"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

interface PresetButtonsProps {
  permissions: TokenPermission[];
  onSelect: (permissions: TokenPermission[]) => void;
}

function PresetButtons({ permissions, onSelect }: PresetButtonsProps) {
  const selected = presetName(permissions);
  const pillClass = (name: string) =>
    `rounded-full px-3 py-1 text-xs ${name === selected ? "pill-active" : "btn-secondary font-medium"}`;

  return (
    <div className="flex flex-wrap gap-2">
      {PERMISSION_PRESETS.map((preset) => (
        <button
          key={preset.name}
          type="button"
          aria-pressed={preset.name === selected}
          onClick={() => onSelect(preset.permissions)}
          className={pillClass(preset.name)}
        >
          {preset.name}
        </button>
      ))}
      {selected === CUSTOM_PRESET && <span className={pillClass(CUSTOM_PRESET)}>{CUSTOM_PRESET}</span>}
    </div>
  );
}

interface CheckboxRowProps {
  label: string;
  hint: string;
  checked: boolean;
  onChange: () => void;
}

function CheckboxRow({ label, hint, checked, onChange }: CheckboxRowProps) {
  const id = useId();
  return (
    <div className="flex items-start gap-2">
      <input
        id={id}
        type="checkbox"
        checked={checked}
        onChange={onChange}
        aria-describedby={hint ? `${id}-hint` : undefined}
        className="mt-0.5 h-4 w-4 shrink-0 rounded border-border accent-primary"
      />
      <div className="min-w-0">
        <label htmlFor={id} className="cursor-pointer break-words text-sm text-foreground">
          {label}
        </label>
        {hint && (
          <p id={`${id}-hint`} className="text-xs text-muted-foreground">
            {hint}
          </p>
        )}
      </div>
    </div>
  );
}
