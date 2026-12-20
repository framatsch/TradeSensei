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

export type SchwabTokenSource = "local" | "remote";

export const SCHWAB_TOKEN_SOURCE_KEY = "schwab_token_source";

/** A credential input; `hint` is shown below the field. */
export type CredentialField = { key: string; label: string; hint?: string };

export const SCHWAB_LOCAL_FIELDS: CredentialField[] = [
  { key: "schwab_app_key", label: "App Key" },
  { key: "schwab_app_secret", label: "App Secret" },
];

export const SCHWAB_REMOTE_FIELDS: CredentialField[] = [
  {
    key: "schwab_token_service_url",
    label: "Token Service URL",
    hint: "Client URL copied from the token service, e.g. https://tokens.example.com/v1/schwab/apps/<app_id>",
  },
  { key: "schwab_token_service_api_key", label: "Token Service API Key" },
];

/** A missing or unknown value means the local OAuth flow. */
export function parseSchwabTokenSource(value: string | undefined): SchwabTokenSource {
  return value === "remote" ? "remote" : "local";
}

export function schwabFieldsFor(source: SchwabTokenSource): CredentialField[] {
  return source === "remote" ? SCHWAB_REMOTE_FIELDS : SCHWAB_LOCAL_FIELDS;
}

/**
 * Credential properties to send for a Schwab account: the token source plus the
 * filled fields of the active source only. Values of the other source stay as stored.
 */
export function schwabCredentialPayload(credentials: Record<string, string>): Record<string, string> {
  const source = parseSchwabTokenSource(credentials[SCHWAB_TOKEN_SOURCE_KEY]);
  const payload: Record<string, string> = { [SCHWAB_TOKEN_SOURCE_KEY]: source };
  for (const field of schwabFieldsFor(source)) {
    const value = credentials[field.key];
    if (value && value.trim() !== "") payload[field.key] = value;
  }
  return payload;
}
