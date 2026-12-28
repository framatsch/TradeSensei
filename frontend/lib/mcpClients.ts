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

export const TOKEN_PLACEHOLDER = "<YOUR_TOKEN>";

const LOCAL_HOSTS = ["localhost", "127.0.0.1"];

interface McpClient {
  name: string;
  hint: string;
  /** What the user copies, in the order it is needed. */
  getSnippets: (url: string, token: string) => { label: string; text: string }[];
}

/** Address of the MCP server that belongs to this web UI. Only the local setup serves it on a port of its own. */
export function getMcpUrl({ protocol, hostname, origin }: Location): string {
  return LOCAL_HOSTS.includes(hostname) ? `${protocol}//${hostname}:8000/mcp` : `${origin}/mcp`;
}

function getDesktopConfig(url: string, token: string): string {
  const { protocol, hostname } = new URL(url);
  const needsAllowHttp = protocol === "http:" && !LOCAL_HOSTS.includes(hostname);
  // Claude Desktop on Windows breaks arguments with spaces, so the header value is a variable.
  const args = ["-y", "mcp-remote", url, "--header", "Authorization:${AUTH_HEADER}", ...(needsAllowHttp ? ["--allow-http"] : [])];
  // Written by hand, because JSON.stringify puts each argument on a line of its own.
  return `{
  "mcpServers": {
    "tradesensei": {
      "command": "npx",
      "args": [${args.map((arg) => JSON.stringify(arg)).join(", ")}],
      "env": { "AUTH_HEADER": ${JSON.stringify(`Bearer ${token}`)} }
    }
  }
}`;
}

export const MCP_CLIENTS: McpClient[] = [
  {
    name: "Claude Desktop",
    hint: "In Claude Desktop, open Settings, Developer, Edit Config. Add this to the file and restart Claude Desktop. Node.js must be installed.",
    getSnippets: (url, token) => [{ label: "claude_desktop_config.json", text: getDesktopConfig(url, token) }],
  },
  {
    name: "Claude connector",
    hint: "In Claude, open Settings, Connectors, Add custom connector, and enter these values as address and request header. Nothing to install, but the address must be reachable from the internet.",
    getSnippets: (url, token) => [
      { label: "URL", text: url },
      { label: "Header name", text: "Authorization" },
      { label: "Header value", text: `Bearer ${token}` },
    ],
  },
  {
    name: "Claude Code",
    hint: "Run this command in a terminal.",
    getSnippets: (url, token) => [
      {
        label: "Terminal",
        text: `claude mcp add --transport http tradesensei ${url} --header "Authorization: Bearer ${token}"`,
      },
    ],
  },
];
