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

import React from "react";
import { render, screen } from "@testing-library/react";
import "@testing-library/jest-dom";
import { AccountDeletedBanner } from "@/components/auth/AccountDeletedBanner";
import { useAuthStore } from "@/stores/authStore";

let mockParams = new URLSearchParams();
jest.mock("next/navigation", () => ({
  useSearchParams: () => mockParams,
}));

describe("AccountDeletedBanner", () => {
  beforeEach(() => {
    useAuthStore.setState({ postLogoutPath: null });
  });

  it("shows the neutral notice when deleted=1", () => {
    mockParams = new URLSearchParams("deleted=1");
    render(<AccountDeletedBanner />);
    expect(screen.getByRole("status")).toHaveTextContent("Your account has been deleted.");
  });

  it("clears postLogoutPath on mount once the user reaches /login", () => {
    useAuthStore.setState({ postLogoutPath: "/login?deleted=1" });
    mockParams = new URLSearchParams("deleted=1");
    render(<AccountDeletedBanner />);
    expect(useAuthStore.getState().postLogoutPath).toBeNull();
  });

  it("renders nothing without the parameter or with another value", () => {
    mockParams = new URLSearchParams();
    const { container, rerender } = render(<AccountDeletedBanner />);
    expect(container).toBeEmptyDOMElement();

    mockParams = new URLSearchParams("deleted=0");
    rerender(<AccountDeletedBanner />);
    expect(container).toBeEmptyDOMElement();
  });
});
