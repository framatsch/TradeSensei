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

import { getMcpUrl, MCP_CLIENTS } from "@/lib/mcpClients";

const desktopArgs = (url: string): string[] => {
  const [snippet] = MCP_CLIENTS[0].getSnippets(url, "pat_abc");
  return JSON.parse(snippet.text).mcpServers.tradesensei.args;
};

describe("getMcpUrl", () => {
  it.each([
    ["https://trades.example.com/settings", "https://trades.example.com/mcp"],
    ["http://192.168.1.5:3000/settings", "http://192.168.1.5:3000/mcp"],
    ["http://localhost:3000/settings", "http://localhost:8000/mcp"],
  ])("derives the address from %s", (page, expected) => {
    expect(getMcpUrl(new URL(page) as unknown as Location)).toBe(expected);
  });
});

describe("Claude Desktop configuration", () => {
  it("has no argument with a space, which Claude Desktop on Windows would break", () => {
    expect(desktopArgs("https://trades.example.com/mcp").filter((arg) => arg.includes(" "))).toEqual([]);
  });

  it("allows http only where mcp-remote would refuse it", () => {
    expect(desktopArgs("http://192.168.1.5/mcp")).toContain("--allow-http");
    expect(desktopArgs("http://localhost:8000/mcp")).not.toContain("--allow-http");
    expect(desktopArgs("https://trades.example.com/mcp")).not.toContain("--allow-http");
  });
});
