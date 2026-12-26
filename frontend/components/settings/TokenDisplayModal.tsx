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

import { McpClientConfig } from "@/components/settings/McpClientConfig";
import { CopyButton } from "@/components/ui/CopyButton";

interface TokenDisplayModalProps {
  token: string;
  name: string;
  onClose: () => void;
}

export function TokenDisplayModal({ token, name, onClose }: TokenDisplayModalProps) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Token Created"
        className="panel-float flex max-h-full w-full max-w-4xl flex-col"
      >
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-4 sm:p-6">
          <div>
            <h3 className="text-lg font-semibold text-foreground">Token Created</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              Save this token now. You will not be able to see it again.
            </p>
            <div className="panel-sub mt-3 p-3">
              <div className="mb-1 flex items-center justify-between gap-2">
                <span className="min-w-0 break-words text-xs text-muted-foreground">{name}</span>
                <CopyButton text={token} label="Copy token" />
              </div>
              <code className="block break-all font-mono text-xs text-foreground">{token}</code>
            </div>
          </div>
          <div>
            <h4 className="mb-2 text-sm font-medium text-foreground">Connect your client</h4>
            <McpClientConfig token={token} />
          </div>
        </div>
        <div className="flex justify-end border-t border-border px-4 py-3 sm:px-6">
          <button type="button" onClick={onClose} className="btn-primary px-3 py-2">
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
