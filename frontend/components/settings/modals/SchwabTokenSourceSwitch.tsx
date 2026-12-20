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

import { useId } from "react";
import { parseSchwabTokenSource, type SchwabTokenSource } from "./schwabTokenSource";

interface Props {
  value: string | undefined;
  onChange: (source: SchwabTokenSource) => void;
  disabled?: boolean;
}

export function SchwabTokenSourceSwitch({ value, onChange, disabled = false }: Props) {
  const name = useId();
  const source = parseSchwabTokenSource(value);

  return (
    <fieldset className="space-y-2" disabled={disabled} data-testid="schwab-token-source-switch">
      <legend className="text-xs font-semibold text-muted-foreground">Token Source</legend>
      <label className="flex items-center gap-2 text-sm text-foreground">
        <input
          type="radio"
          name={`${name}-token-source`}
          checked={source === "local"}
          onChange={() => onChange("local")}
          data-testid="schwab-token-source-local"
        />
        Local login (App Key and App Secret)
      </label>
      <label className="flex items-center gap-2 text-sm text-foreground">
        <input
          type="radio"
          name={`${name}-token-source`}
          checked={source === "remote"}
          onChange={() => onChange("remote")}
          data-testid="schwab-token-source-remote"
        />
        Schwab token service
      </label>
      <p className="text-xs text-muted-foreground" data-testid="schwab-token-source-hint">
        Warning: a local login for a Schwab app that a token service also manages revokes the token
        service&apos;s refresh token. Use the local login only for an app that no token service manages.
      </p>
    </fieldset>
  );
}
