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

import { useState } from "react";
import { CopyButton } from "@/components/ui/CopyButton";
import { getMcpUrl, MCP_CLIENTS, TOKEN_PLACEHOLDER } from "@/lib/mcpClients";

interface McpClientConfigProps {
  /** The value of a token that was just created. Without it the snippets contain a placeholder. */
  token?: string;
}

export function McpClientConfig({ token = TOKEN_PLACEHOLDER }: McpClientConfigProps) {
  const [client, setClient] = useState(MCP_CLIENTS[0]);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {MCP_CLIENTS.map((item) => (
          <button
            key={item.name}
            type="button"
            aria-pressed={item === client}
            onClick={() => setClient(item)}
            className={`rounded-full px-3 py-1 text-xs ${item === client ? "pill-active" : "btn-secondary font-medium"}`}
          >
            {item.name}
          </button>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">{client.hint}</p>
      {client.getSnippets(getMcpUrl(window.location), token).map(({ label, text }) => (
        <div key={label} className="panel-sub p-3">
          <div className="mb-1 flex items-center justify-between gap-2">
            <span className="text-xs text-muted-foreground">{label}</span>
            <CopyButton key={client.name} text={text} label={`Copy ${label}`} />
          </div>
          <pre className="whitespace-pre-wrap break-all font-mono text-xs text-foreground">{text}</pre>
        </div>
      ))}
    </div>
  );
}
