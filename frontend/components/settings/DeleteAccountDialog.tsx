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

/**
 * DeleteAccountDialog — confirmation modal for permanent self-deletion.
 *
 * Local accounts confirm with their password, OAuth accounts by typing their
 * exact username. The dialog is mounted only while open, so closing it
 * discards the input and any error.
 */

"use client";

import { useEffect, useRef, useState } from "react";
import { useDeleteAccount } from "@/hooks/useAuth";

/** Everything that is removed together with the account. */
export const DELETED_DATA_ITEMS = [
  "Portfolios and trading accounts",
  "Trades and executions",
  "Journal notes and playbooks",
  "Daily check-ins",
  "Uploaded files and screenshots",
  "Settings and API tokens",
] as const;

interface DeleteAccountDialogProps {
  username: string;
  /** Sign-in method of the user: "local" or an OAuth provider name. */
  provider: string;
  onClose: () => void;
}

export function DeleteAccountDialog({ username, provider, onClose }: DeleteAccountDialogProps) {
  const isLocal = provider === "local";
  const [value, setValue] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const { mutate, isPending, error, reset } = useDeleteAccount();

  const isValid = isLocal ? value.length > 0 : value === username;

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isPending) onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [isPending, onClose]);

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!isValid || isPending) return;
    mutate(isLocal ? { password: value } : { confirm: value });
  };

  const handleChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    setValue(event.target.value);
    if (error) reset();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-account-heading"
        className="w-full max-w-md panel-float p-6"
      >
        <h3 id="delete-account-heading" className="text-lg font-semibold text-danger">
          Delete your account?
        </h3>
        <p className="mt-2 text-sm text-muted-foreground">
          This is permanent and cannot be undone. The following will be deleted:
        </p>
        <ul className="mt-2 list-disc space-y-0.5 pl-5 text-sm text-foreground">
          {DELETED_DATA_ITEMS.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>

        <form onSubmit={handleSubmit} className="mt-5 space-y-3">
          <div>
            <label htmlFor="delete-account-input" className="mb-1 block text-sm font-medium text-foreground">
              {isLocal ? (
                "Current password"
              ) : (
                <>
                  Type <span className="font-mono">{username}</span> to confirm
                </>
              )}
            </label>
            <input
              id="delete-account-input"
              ref={inputRef}
              type={isLocal ? "password" : "text"}
              autoComplete={isLocal ? "current-password" : "off"}
              value={value}
              onChange={handleChange}
              disabled={isPending}
              className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
            />
          </div>

          {error && (
            <p role="alert" className="text-sm text-danger surface-danger border rounded-md px-3 py-2">
              {error.message}
            </p>
          )}

          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              disabled={isPending}
              className="rounded-md border border-border bg-secondary px-3 py-2 text-sm font-medium text-foreground hover:bg-secondary/80 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!isValid || isPending}
              className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm font-medium text-danger hover:bg-danger/20 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isPending ? "Deleting..." : "Permanently delete account"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
