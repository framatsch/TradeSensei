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

import { render, screen } from "@testing-library/react";

import { NetPrice } from "@/components/trades/NetPrice";

describe("NetPrice", () => {
  it.each([
    ["0.67", "$0.67 Cr"],
    ["-0.73", "$0.73 Db"],
    ["1.615", "$1.615 Cr"],
    ["0.33333333", "$0.3333 Cr"],
    ["-1234.5", "$1,234.50 Db"],
    ["0", "$0.00"],
    ["-0.00000033", "$0.00"],
  ])("shows %s as %s", (value, visible) => {
    const { container } = render(<NetPrice value={value} />);
    container.querySelectorAll(".sr-only").forEach((element) => element.remove());
    expect(container).toHaveTextContent(new RegExp(`^${visible.replace(/[$.]/g, "\\$&")}$`));
  });

  it.each([null, undefined])("shows a dash for %s", (value) => {
    const { container } = render(<NetPrice value={value} />);
    expect(container).toHaveTextContent(/^—$/);
  });

  it("reads the mark as a word, keeps it on one line and uses no signal colour", () => {
    const { container } = render(<NetPrice value="0.67" />);
    expect(screen.getByText("Cr")).toHaveAttribute("aria-hidden", "true");
    expect(screen.getByText("credit")).toHaveClass("sr-only");
    expect(container.firstChild).toHaveClass("whitespace-nowrap");
    expect(container.innerHTML).not.toMatch(/success|danger/);
  });
});
