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
 * Zustand store for authentication state (token + current user).
 */

import { create } from "zustand";
import type { User } from "@/lib/types";

interface AuthState {
  token: string | null;
  user: User | null;
  /** True once hydrate() has read from localStorage — prevents false redirects. */
  hydrated: boolean;
  /**
   * Where the dashboard guard sends the user after logout. Null means the
   * plain `/login`. Set by flows that land on a specific login URL (e.g.
   * account deletion) so the guard does not override their redirect.
   */
  postLogoutPath: string | null;
  setToken: (token: string) => void;
  setUser: (user: User) => void;
  logout: (postLogoutPath?: string) => void;
  clearPostLogoutPath: () => void;
  hydrate: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  token: null,
  user: null,
  hydrated: false,
  postLogoutPath: null,

  setToken: (token: string) => {
    if (typeof window !== "undefined") {
      localStorage.setItem("access_token", token);
    }
    set({ token, postLogoutPath: null });
  },

  setUser: (user: User) => {
    set({ user });
  },

  logout: (postLogoutPath?: string) => {
    if (typeof window !== "undefined") {
      localStorage.removeItem("access_token");
    }
    set({ token: null, user: null, postLogoutPath: postLogoutPath ?? null });
  },

  clearPostLogoutPath: () => {
    set({ postLogoutPath: null });
  },

  hydrate: () => {
    if (typeof window !== "undefined") {
      try {
        const token = localStorage.getItem("access_token");
        set({ token: token ?? null, hydrated: true });
      } catch (error) {
        console.warn("localStorage access denied:", error);
        set({ token: null, hydrated: true });
      }
    }
  },
}));
