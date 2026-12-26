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

import type { TokenPermission } from "@/lib/api";

interface PermissionInfo {
  label: string;
  hint: string;
  /** The reading permission of the area. A changing permission is refused without it. */
  needs?: TokenPermission;
}

export const TOKEN_PERMISSIONS: Record<TokenPermission, PermissionInfo> = {
  "trades:read": { label: "Read trades", hint: "Search and open trades with their legs, notes and images." },
  "trades:document": {
    label: "Document trades",
    hint: "Write journals and notes, set tags, annotations and playbooks.",
    needs: "trades:read",
  },
  "trades:edit": { label: "Change trades", hint: "Close trades and correct their legs.", needs: "trades:read" },
  "checkins:read": { label: "Read check-ins", hint: "Search and open check-ins." },
  "checkins:write": { label: "Change check-ins", hint: "Set tags and annotations of check-ins.", needs: "checkins:read" },
  "playbooks:read": { label: "Read playbooks", hint: "List and open playbooks." },
  "playbooks:write": { label: "Change playbooks", hint: "Create and edit playbooks.", needs: "playbooks:read" },
  "tags:write": { label: "Change tags and annotations", hint: "Create, edit and delete them for all your data." },
  "reports:read": { label: "Read reports", hint: "Key figures per month, symbol and asset class, without single trades." },
  "import:run": { label: "Start broker import", hint: "Load new trades from the broker and see when the last import ran." },
};

export const PERMISSION_AREAS: { name: string; permissions: TokenPermission[] }[] = [
  { name: "Trades", permissions: ["trades:read", "trades:document", "trades:edit"] },
  { name: "Check-ins", permissions: ["checkins:read", "checkins:write"] },
  { name: "Playbooks", permissions: ["playbooks:read", "playbooks:write"] },
  { name: "Tags and annotations", permissions: ["tags:write"] },
  { name: "Reports", permissions: ["reports:read"] },
  { name: "Broker import", permissions: ["import:run"] },
];

const ORDER = PERMISSION_AREAS.flatMap((area) => area.permissions);

const READ_ONLY: TokenPermission[] = ["trades:read", "checkins:read", "playbooks:read", "reports:read"];
const DOCUMENT_TRADES: TokenPermission[] = [
  ...READ_ONLY,
  "trades:document",
  "checkins:write",
  "playbooks:write",
  "tags:write",
];

/** The first one is preselected for a new token. */
export const PERMISSION_PRESETS: { name: string; permissions: TokenPermission[] }[] = [
  { name: "Read only", permissions: READ_ONLY },
  { name: "Reports only", permissions: ["reports:read"] },
  { name: "Document trades", permissions: DOCUMENT_TRADES },
  { name: "Document and change trades", permissions: [...DOCUMENT_TRADES, "trades:edit"] },
];

export const CUSTOM_PRESET = "Custom";

export function sortPermissions(permissions: TokenPermission[]): TokenPermission[] {
  return ORDER.filter((permission) => permissions.includes(permission));
}

export function presetName(permissions: TokenPermission[]): string {
  const key = sortPermissions(permissions).join();
  return PERMISSION_PRESETS.find((preset) => sortPermissions(preset.permissions).join() === key)?.name ?? CUSTOM_PRESET;
}

/** Tick or untick a permission together with the ones that depend on it. */
export function togglePermission(permissions: TokenPermission[], changed: TokenPermission): TokenPermission[] {
  if (permissions.includes(changed)) {
    return permissions.filter((item) => item !== changed && TOKEN_PERMISSIONS[item].needs !== changed);
  }
  const { needs } = TOKEN_PERMISSIONS[changed];
  return sortPermissions([...permissions, changed, ...(needs ? [needs] : [])]);
}
