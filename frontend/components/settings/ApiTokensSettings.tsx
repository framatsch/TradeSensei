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
import type { PatGenerateResponse, PatRead } from "@/lib/api";
import { McpClientConfig } from "@/components/settings/McpClientConfig";
import { TokenDialog } from "@/components/settings/TokenDialog";
import { TokenDisplayModal } from "@/components/settings/TokenDisplayModal";
import { TokenList } from "@/components/settings/TokenList";
import { TOKEN_PLACEHOLDER } from "@/lib/mcpClients";

export function ApiTokensSettings() {
  const [dialog, setDialog] = useState<{ token?: PatRead } | null>(null);
  const [generatedToken, setGeneratedToken] = useState<PatGenerateResponse | null>(null);

  return (
    <>
      <div className="space-y-6">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-foreground">API &amp; Tokens</h3>
            <p className="mt-0.5 text-xs text-muted-foreground">
              Generate personal access tokens for MCP integrations, and change or revoke them anytime.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setDialog({})}
            className="btn-primary shrink-0 px-3 py-1.5"
          >
            Generate New Token
          </button>
        </div>

        <Disclosure title="What can I do with MCP?">
          <ul className="list-disc space-y-1 pl-4">
            <li>
              Performance discovery: &quot;Show me all losing trades from last week where my Mood annotation was below 5.&quot;
            </li>
            <li>
              Automated enrichment: &quot;Tag my trades from May 6th 2026 afternoon with Macro Volatility and add a note.&quot;
            </li>
            <li>
              Strategy creation: &quot;Create a Breakout Momentum playbook from these rules: ...&quot;
            </li>
            <li>
              Pattern analysis: &quot;What is my win rate on LONG EQUITY trades in the first hour of the day?&quot;
            </li>
          </ul>
          <p>
            Agents connect at <code className="font-mono text-foreground">/mcp</code>. What they may do and which
            accounts they see is set for each token, and you can change it anytime with &quot;Edit&quot;.
          </p>
          <a
            href="/help#mcp-integration"
            className="text-primary hover:underline"
          >
            Learn more
          </a>
        </Disclosure>

        <Disclosure title="How do I connect a client?">
          <p>
            Replace <code className="font-mono text-foreground">{TOKEN_PLACEHOLDER}</code> with the value of your token.
            It is shown only once, when you generate the token.
          </p>
          <McpClientConfig />
        </Disclosure>

        <TokenList onEdit={(token) => setDialog({ token })} />
      </div>

      {dialog && (
        <TokenDialog
          // A new dialog per token: values of another token must never be saved to this one.
          key={dialog.token?.id ?? "new"}
          token={dialog.token}
          onClose={() => setDialog(null)}
          onCreated={(token) => setGeneratedToken(token)}
        />
      )}

      {generatedToken && (
        <TokenDisplayModal
          token={generatedToken.token}
          name={generatedToken.name}
          onClose={() => setGeneratedToken(null)}
        />
      )}
    </>
  );
}

interface DisclosureProps {
  title: string;
  children: React.ReactNode;
}

function Disclosure({ title, children }: DisclosureProps) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <div className="rounded-md border border-border bg-card">
      <button
        type="button"
        onClick={() => setIsOpen((prev) => !prev)}
        className="flex w-full items-center justify-between px-3 py-2 text-left text-sm font-medium text-foreground hover:bg-[color-mix(in_srgb,var(--muted)_40%,transparent)]"
        aria-expanded={isOpen}
      >
        <span>{title}</span>
        <span className="text-xs text-muted-foreground">{isOpen ? "Hide" : "Show"}</span>
      </button>
      {isOpen && (
        <div className="space-y-2 border-t border-border px-3 py-3 text-xs text-muted-foreground">{children}</div>
      )}
    </div>
  );
}
