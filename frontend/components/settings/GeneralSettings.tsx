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

import { useEffect, useState } from "react";
import { useSettings, useUpdateSettings } from "@/hooks/useSettings";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "react-hot-toast";
import { useTheme } from "next-themes";
import type { Theme } from "@/lib/types";
import { clearCacheApiV1MarketDataCacheDelete } from "@/lib/api";
import { useCurrentUser } from "@/hooks/useAuth";
import { DELETED_DATA_ITEMS, DeleteAccountDialog } from "@/components/settings/DeleteAccountDialog";

// ─── Theme selector ────────────────────────────────────────────────────────

const THEME_OPTIONS: { value: Theme; label: string; icon: React.ReactNode }[] = [
  {
    value: "system",
    label: "System",
    icon: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="w-4 h-4">
        <rect x="2" y="3" width="20" height="14" rx="2" />
        <path d="M8 21h8M12 17v4" />
      </svg>
    ),
  },
  {
    value: "light",
    label: "Light",
    icon: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="w-4 h-4">
        <circle cx="12" cy="12" r="5" />
        <line x1="12" y1="1" x2="12" y2="3" />
        <line x1="12" y1="21" x2="12" y2="23" />
        <line x1="4.22" y1="4.22" x2="5.64" y2="5.64" />
        <line x1="18.36" y1="18.36" x2="19.78" y2="19.78" />
        <line x1="1" y1="12" x2="3" y2="12" />
        <line x1="21" y1="12" x2="23" y2="12" />
        <line x1="4.22" y1="19.78" x2="5.64" y2="18.36" />
        <line x1="18.36" y1="5.64" x2="19.78" y2="4.22" />
      </svg>
    ),
  },
  {
    value: "dark",
    label: "Dark",
    icon: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="w-4 h-4">
        <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
      </svg>
    ),
  },
];

function formatAuthProvider(provider: string | undefined): string {
  if (!provider || provider === "local") return "Password";
  if (provider.toLowerCase() === "oidc") return "OIDC";
  return provider.charAt(0).toUpperCase() + provider.slice(1);
}

export function GeneralSettings() {
  const { data: settings, isLoading } = useSettings();
  const { mutateAsync: updateSettings } = useUpdateSettings();
  const queryClient = useQueryClient();

  const [candlesBefore, setCandlesBefore] = useState<string>("20");
  const [candlesAfter, setCandlesAfter] = useState<string>("10");
  const [showPostExit, setShowPostExit] = useState<boolean>(false);
  const [homeRoute, setHomeRoute] = useState<"/dashboard" | "/dashboard/trades" | "/dashboard/library" | "/dashboard/checkins">("/dashboard");
  const [chartIntervals, setChartIntervals] = useState<Array<"1h" | "4h" | "1d" | "1w">>(["1h", "4h", "1d", "1w"]);

  const { theme, setTheme } = useTheme();
  const [selectedTheme, setSelectedTheme] = useState<Theme>((theme as Theme) || "dark");

  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { data: currentUser } = useCurrentUser();
  const [showDeleteAccount, setShowDeleteAccount] = useState(false);

  const [showClearCacheConfirm, setShowClearCacheConfirm] = useState(false);
  const [isClearingCache, setIsClearingCache] = useState(false);

  const handleClearCache = async () => {
    setIsClearingCache(true);
    try {
      await clearCacheApiV1MarketDataCacheDelete();
      toast.success("Chart candles cache cleared successfully");
    } catch (err) {
      console.error("Failed to clear cache:", err);
      toast.error("Failed to clear chart candles cache");
    } finally {
      setIsClearingCache(false);
      setShowClearCacheConfirm(false);
    }
  };


  useEffect(() => {
    if (settings) {
      setCandlesBefore(String(settings.chart_candles_before ?? 20));
      setCandlesAfter(String(settings.chart_candles_after ?? 10));
      setShowPostExit(settings.chart_show_post_exit ?? false);
      setHomeRoute(settings.home_route ?? "/dashboard");
      setChartIntervals(settings.chart_intervals ?? ["1h", "4h", "1d", "1w"]);
      if (settings.theme) {
        setSelectedTheme(settings.theme);
      }
    }
  }, [settings]);

  const handleSave = async () => {
    setError(null);
    const before = parseInt(candlesBefore, 10);
    const after = parseInt(candlesAfter, 10);

    if (isNaN(before) || before <= 0) {
      setError("Candles before entry must be a positive whole number");
      return;
    }
    if (isNaN(after) || after <= 0) {
      setError("Candles after exit must be a positive whole number");
      return;
    }

    if (chartIntervals.length === 0) {
      setError("At least one chart timeframe must be selected.");
      return;
    }

    setIsSaving(true);
    try {
      await updateSettings({
        chart_candles_before: before,
        chart_candles_after: after,
        chart_show_post_exit: showPostExit,
        home_route: homeRoute,
        theme: selectedTheme,
        chart_intervals: chartIntervals,
      });
      setTheme(selectedTheme);
      toast.success("Settings saved successfully");
      queryClient.invalidateQueries({ queryKey: ["users", "me", "settings"] });
    } catch (err) {
      toast.error("Failed to save settings");
      // Revert form state
      if (settings) {
        setCandlesBefore(String(settings.chart_candles_before ?? 20));
        setCandlesAfter(String(settings.chart_candles_after ?? 10));
        setShowPostExit(settings.chart_show_post_exit ?? false);
        setHomeRoute(settings.home_route ?? "/dashboard");
        setChartIntervals(settings.chart_intervals ?? ["1h", "4h", "1d", "1w"]);
        setSelectedTheme(settings.theme ?? ((theme as Theme) || "dark"));
      }
    } finally {
      setIsSaving(false);
    }
  };

  const handleThemeChange = (value: Theme) => {
    setSelectedTheme(value);
  };

  const handleIntervalToggle = (interval: "1h" | "4h" | "1d" | "1w") => {
    setChartIntervals((prev) => {
      if (prev.includes(interval)) {
        return prev.filter((i) => i !== interval);
      } else {
        // preserve order: 1h, 4h, 1d, 1w
        const order = ["1h", "4h", "1d", "1w"];
        const next = [...prev, interval];
        return next.sort((a, b) => order.indexOf(a) - order.indexOf(b));
      }
    });
  };

  if (isLoading) {
    return (
      <div className="space-y-6 max-w-lg opacity-50 pointer-events-none animate-pulse">
        <div className="h-20 bg-muted rounded-lg" />
        <div className="h-20 bg-muted rounded-lg" />
        <div className="h-20 bg-muted rounded-lg" />
        <div className="h-20 bg-muted rounded-lg" />
      </div>
    );
  }

  return (
    <div className="space-y-8 max-w-lg">
      <div>
        <h3 className="text-lg font-medium text-foreground">General</h3>
        <p className="text-sm text-muted-foreground mt-1">
          Customize your interface theme, chart display defaults and home page.
        </p>
      </div>

      <div className="space-y-6">
        {/* ── Theme ─────────────────────────────────────────────────────── */}
        <div>
          <label className="block text-sm font-medium text-foreground mb-1">
            Theme
          </label>
          <div className="flex gap-2 mt-1">
            {THEME_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                onClick={() => handleThemeChange(opt.value)}
                className={`flex items-center gap-2 px-4 py-2.5 rounded-lg text-sm font-medium border transition-colors duration-200 ${
                  selectedTheme === opt.value
                    ? "bg-primary text-primary-foreground border-primary"
                    : "bg-card text-muted-foreground border-border hover:bg-muted"
                }`}
              >
                {opt.icon}
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        <hr className="border-border" />

        <div>
          <label className="block text-sm font-medium text-foreground mb-1">
            Candles before entry
          </label>
          <input
            type="number"
            min="1"
            step="1"
            value={candlesBefore}
            onChange={(e) => setCandlesBefore(e.target.value)}
            className="w-full bg-background border border-border rounded-md px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary"
          />
        </div>

        <div>
          <label className="block text-sm font-medium text-foreground mb-1">
            Candles after exit
          </label>
          <input
            type="number"
            min="1"
            step="1"
            value={candlesAfter}
            onChange={(e) => setCandlesAfter(e.target.value)}
            className="w-full bg-background border border-border rounded-md px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary"
          />
        </div>

        <div className="flex items-center gap-3">
          <button
            type="button"
            role="switch"
            aria-checked={showPostExit}
            onClick={() => setShowPostExit(!showPostExit)}
            className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center justify-center rounded-full transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-primary focus:ring-offset-2 ${
              showPostExit ? "bg-primary" : "bg-muted"
            }`}
          >
            <span
              aria-hidden="true"
              className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-[#f4f4f5] shadow ring-0 transition duration-200 ease-in-out ${
                showPostExit ? "translate-x-4" : "translate-x-0"
              }`}
            />
          </button>
          <label className="text-sm font-medium text-foreground cursor-pointer" onClick={() => setShowPostExit(!showPostExit)}>
            Show post-exit candles by default
          </label>
        </div>

        <div>
          <label className="block text-sm font-medium text-foreground mb-1">
            Default Home Page
          </label>
          <select
            value={homeRoute}
            onChange={(e) => {
              const route = e.target.value;
              if (route === "/dashboard" || route === "/dashboard/trades" || route === "/dashboard/library" || route === "/dashboard/checkins") {
                setHomeRoute(route);
              }
            }}
            className="w-full bg-background border border-border rounded-md px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary"
          >
            <option value="/dashboard">Portfolio Workspace</option>
            <option value="/dashboard/trades">Trading Log</option>
            <option value="/dashboard/library">Global Library</option>
            <option value="/dashboard/checkins">Market Check-in</option>
          </select>
        </div>

        <hr className="border-border" />

        <div>
          <label className="block text-sm font-medium text-foreground mb-1">
            Chart Timeframes
          </label>
          <p className="text-xs text-muted-foreground mb-3">
            Select which intervals should be available when viewing charts. Useful if your market data provider only supports certain timeframes (e.g., EOD only).
          </p>
          <div className="flex gap-3">
            {(["1h", "4h", "1d", "1w"] as const).map((interval) => (
              <label key={interval} className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={chartIntervals.includes(interval)}
                  onChange={() => handleIntervalToggle(interval)}
                  className="rounded border-border text-primary focus:ring-primary h-4 w-4"
                />
                <span className="text-sm text-foreground uppercase">{interval}</span>
              </label>
            ))}
          </div>
        </div>

        <div className="pt-2">
          <label className="block text-sm font-medium text-foreground mb-1">
            Chart Cache
          </label>
          <div className="bg-destructive/10 border border-destructive/20 rounded-md p-3 mb-3">
            <p className="text-sm font-semibold text-destructive flex items-center gap-1.5 mb-1">
              <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>
              Danger: Global Cache Deletion
            </p>
            <p className="text-xs text-destructive/90">
              This action clears the entire globally cached chart data for all symbols. Because market data is shared, this will force a fresh fetch from the market data provider for <b>all users across the entire platform</b>.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setShowClearCacheConfirm(true)}
            className="px-4 py-2 border border-border rounded-md text-sm font-medium text-foreground bg-secondary hover:bg-secondary/80 transition-colors"
          >
            Clear chart candles cache
          </button>
        </div>


        {error && (
          <p className="text-sm text-danger mt-2">{error}</p>
        )}

        <div className="pt-4">
          <button
            onClick={handleSave}
            disabled={isSaving || (error !== null && error !== "")}
            className="px-4 py-2 bg-primary text-primary-foreground rounded-md text-sm font-medium disabled:opacity-50 transition-opacity"
          >
            {isSaving ? "Saving..." : "Save Settings"}
          </button>
        </div>
      </div>

      <section
        aria-labelledby="danger-zone-heading"
        className="solid-card space-y-3 border border-danger/40 p-4"
      >
        <h3 id="danger-zone-heading" className="text-lg font-medium text-danger">
          Danger zone
        </h3>
        {currentUser && (
          <p className="text-sm text-muted-foreground">
            Signed in as <span className="font-mono text-foreground">{currentUser.username}</span> via{" "}
            <span className="text-foreground">
              {formatAuthProvider(currentUser.provider)}
            </span>
            .
          </p>
        )}
        <p className="text-sm text-muted-foreground">
          Deleting your account is permanent and cannot be undone. The following will be deleted:
        </p>
        <ul className="list-disc space-y-0.5 pl-5 text-sm text-foreground">
          {DELETED_DATA_ITEMS.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
        <button
          type="button"
          onClick={() => setShowDeleteAccount(true)}
          disabled={!currentUser}
          className="rounded-md border border-danger/30 bg-danger/10 px-4 py-2 text-sm font-medium text-danger hover:bg-danger/20 disabled:cursor-not-allowed disabled:opacity-50"
        >
          Delete my account
        </button>
      </section>

      {showDeleteAccount && currentUser && (
        <DeleteAccountDialog
          username={currentUser.username}
          provider={currentUser.provider ?? "local"}
          onClose={() => setShowDeleteAccount(false)}
        />
      )}

      {showClearCacheConfirm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-background/80">
          <div className="panel-float p-6 max-w-sm w-full">
            <h3 className="text-lg font-medium text-destructive flex items-center gap-2 mb-2">
              <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>
              Clear Global Chart Cache?
            </h3>
            <p className="text-sm text-muted-foreground mb-6">
              This will delete the entire locally cached chart data for all symbols. Fresh data will be fetched on demand. <b>Warning: This affects all users across the entire platform.</b>
            </p>
            <div className="flex justify-end gap-3">
              <button
                type="button"
                onClick={() => setShowClearCacheConfirm(false)}
                className="px-4 py-2 text-sm font-medium rounded-md border border-border bg-secondary text-foreground hover:bg-secondary/80 transition-colors"
                disabled={isClearingCache}
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleClearCache}
                className="px-4 py-2 text-sm font-medium rounded-md bg-destructive/10 text-destructive hover:bg-destructive/20 border border-destructive/20 transition-colors flex items-center justify-center"
                disabled={isClearingCache}
              >
                {isClearingCache ? "Clearing..." : "Yes, clear cache"}
              </button>
            </div>
          </div>
        </div>
      )}

    </div>
  );
}
