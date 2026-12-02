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

/**
 * AccountDeletedBanner — reads the `?deleted=1` query parameter and shows a
 * neutral confirmation after the user deleted their own account. Deliberately
 * not styled with market-signal colors.
 */

"use client";

import { useEffect } from "react";
import { useSearchParams } from "next/navigation";
import { useAuthStore } from "@/stores/authStore";

export function AccountDeletedBanner() {
  const searchParams = useSearchParams();

  useEffect(() => {
    if (useAuthStore.getState().postLogoutPath) {
      useAuthStore.getState().clearPostLogoutPath();
    }
  }, []);

  if (searchParams.get("deleted") !== "1") return null;

  return (
    <div role="status" className="mb-4 rounded-md border border-border bg-muted px-3 py-2 text-sm text-foreground">
      Your account has been deleted.
    </div>
  );
}
