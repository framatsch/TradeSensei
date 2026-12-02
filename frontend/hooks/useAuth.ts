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
 * React Query hook + mutations for authentication (login, register, logout,
 * current user).
 */

"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import {
  deleteMeApiV1UsersMeDelete,
  getConfigApiV1AuthConfigGet,
  getMeApiV1UsersMeGet,
  getSettingsApiV1UsersMeSettingsGet,
  loginApiV1AuthTokenPost,
  logoutApiV1AuthLogoutPost,
} from "@/lib/api/index";
import { useAuthStore } from "@/stores/authStore";
import { resetInterceptors } from "@/lib/apiInterceptors";
import { resolveHomeRoute } from "@/lib/homeRoute";
import { extractApiError } from "@/lib/apiErrors";
import type { DeleteAccountRequest } from "@/lib/api/index";
import type {
  AuthConfigResponse,
  TokenResponse,
  User,
} from "@/lib/types";

// ─── Auth Config ──────────────────────────────────────────────────────────────

export function useAuthConfig() {
  return useQuery<AuthConfigResponse, Error>({
    queryKey: ["authConfig"],
    queryFn: async () => {
      const { data, error } = await getConfigApiV1AuthConfigGet();
      if (error || !data) throw error ?? new Error("Request failed: no data returned");
      // This endpoint does not use ResponseEnvelope, returns AuthConfigResponse directly
      return data as unknown as AuthConfigResponse;
    },
    staleTime: 1000 * 60 * 60 * 24, // 24 hours
  });
}

// ─── Current user ─────────────────────────────────────────────────────────────

export function useCurrentUser() {
  const token = useAuthStore((s) => s.token);

  return useQuery<User, Error>({
    queryKey: ["currentUser"],
    queryFn: async () => {
      const { data, error } = await getMeApiV1UsersMeGet();
      if (error || !data) throw error ?? new Error("Request failed: no data returned");
      return (data as unknown as { data: User }).data;
    },
    enabled: !!token,
    staleTime: 5 * 60 * 1000,
  });
}

// ─── Login ────────────────────────────────────────────────────────────────────

interface LoginCredentials {
  username: string;
  password: string;
}

export function useLogin() {
  const setToken = useAuthStore((s) => s.setToken);
  const setUser = useAuthStore((s) => s.setUser);
  const queryClient = useQueryClient();
  const router = useRouter();

  return useMutation<TokenResponse, Error, LoginCredentials>({
    mutationFn: async ({ username, password }) => {
      const { data, error } = await loginApiV1AuthTokenPost({
        body: { username, password, grant_type: "password" },
      });
      if (error || !data) throw error ?? new Error("Request failed: no data returned");
      return data as unknown as TokenResponse;
    },
    onSuccess: async (data) => {
      // Reset the redirect-guard so a future 401 after re-login triggers the
      // logout flow again (without this, the flag stays true after session expiry
      // → re-login → next 401 is silently ignored).
      resetInterceptors();
      setToken(data.access_token);
      // Fetch the current user after login — token is now in localStorage via setToken
      const { data: meData, error: meError } = await getMeApiV1UsersMeGet();
      if (!meError && meData) {
        setUser((meData as unknown as { data: User }).data);
      }
      const { data: settingsData } = await getSettingsApiV1UsersMeSettingsGet();
      const homeRoute = resolveHomeRoute((settingsData as { data?: { home_route?: string } } | null)?.data?.home_route);
      await queryClient.invalidateQueries({ queryKey: ["currentUser"] });
      await queryClient.invalidateQueries({ queryKey: ["users", "me", "settings"] });
      router.push(homeRoute);
    },
  });
}

// ─── Logout ───────────────────────────────────────────────────────────────────

export function useLogout() {
  const logout = useAuthStore((s) => s.logout);
  const queryClient = useQueryClient();
  const router = useRouter();

  return useMutation<void, Error, void>({
    mutationFn: async () => {
      try {
        await logoutApiV1AuthLogoutPost();
      } catch {
        // Even if the backend call fails, clear local state
      }
    },
    onSettled: () => {
      logout();
      queryClient.clear();
      router.push("/login");
    },
  });
}

// ─── Delete account ───────────────────────────────────────────────────────────

const DELETED_LOGIN_PATH = "/login?deleted=1";

/**
 * Permanently delete the signed-in user's account.
 *
 * The backend answers a wrong password with 403 (not 401) so the global 401
 * interceptor does not treat it as an expired session. On success the local
 * session is cleared and the user lands on `/login?deleted=1`.
 */
export function useDeleteAccount() {
  const logout = useAuthStore((s) => s.logout);
  const queryClient = useQueryClient();
  const router = useRouter();

  return useMutation<void, Error, DeleteAccountRequest>({
    mutationFn: async (body) => {
      const { error, response } = await deleteMeApiV1UsersMeDelete({ body });
      if (response?.ok) return;
      if (response?.status === 403) throw new Error("Incorrect password.");
      if (response?.status === 422) {
        const detail = (error as { detail?: { code?: string } } | null | undefined)?.detail;
        if (detail?.code === "CONFIRMATION_MISMATCH") {
          throw new Error("Confirmation does not match your username.");
        }
      }
      throw new Error(extractApiError(error, "Could not delete your account. Please try again."));
    },
    onSuccess: () => {
      // Pass the target to the store: logout() empties the token, which makes
      // the dashboard guard redirect to /login and would drop "?deleted=1".
      logout(DELETED_LOGIN_PATH);
      queryClient.clear();
      router.replace(DELETED_LOGIN_PATH);
    },
  });
}
