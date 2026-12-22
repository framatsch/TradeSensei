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
 * ImportForm — account-first import: API sync or multi-file upload.
 *
 * Step 1: Select account.
 * Step 2: Choose import method:
 *   - API Sync (IBKR/Schwab): with DateRangeVisualizer for Flex, days-picker for Schwab.
 *   - File Upload (all): multi-file selection, sequential queue with per-file progress.
 */

"use client";

import { useState, useRef, useCallback, useEffect } from "react";
import { Copy, CheckCircle2, ChevronDown, ChevronUp } from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useAccounts, useUpdateAccount } from "@/hooks/useAccounts";
import { usePortfolioStore } from "@/stores/portfolioStore";
import { Spinner } from "@/components/ui/Spinner";
import { FileQueue, FileQueueSummary } from "@/components/imports/FileQueue";
import { ImportLogLine } from "@/components/imports/ImportLogLine";
import { ImportDateRange } from "@/components/imports/ImportDateRange";
import { capabilityFor } from "@/components/imports/ImportCapability";
import { GenericImportCard } from "@/components/imports/GenericImportCard";
import type { QueuedFile } from "@/components/imports/FileQueue";
import type { ImportResult, BrokerSyncResult, ResponseEnvelope, AccountType, FlexFromDatePreset } from "@/lib/types";
import { client } from "@/lib/api/client.gen";
import { syncAccountApiV1BrokerSyncAccountIdPost } from "@/lib/api";
import { extractApiError } from "@/lib/apiErrors";
import {
  SNAPTRADE_AUTHORIZATION_EXPIRED,
  openPortalInNewTab,
  useSnapTradePortalUrl,
} from "@/hooks/useSnapTradeLink";

/** Multipart upload via raw fetch — bypasses the JSON body serializer of the SDK client. */
async function multipartPost(path: string, formData: FormData): Promise<ResponseEnvelope<ImportResult>> {
  const token = localStorage.getItem("access_token");
  const baseUrl = client.getConfig().baseUrl ?? "";
  const res = await fetch(`${baseUrl}${path}`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw err;
  }
  return res.json();
}

// Type badge helper
const TYPE_LABEL: Record<AccountType, string> = {
  manual: "Manual",
  schwab: "Schwab",
  ibkr: "IBKR",
  generic: "Other broker (generic file)",
  snaptrade: "SnapTrade",
};

// Accepted file extensions per account type
const ACCOUNT_ACCEPT: Record<AccountType, string> = {
  ibkr: ".xml",
  schwab: ".json",
  manual: "",
  generic: ".json,.csv",
  snaptrade: "",
};

// Human-readable format hint per account type
const ACCOUNT_FORMAT_HINT: Record<AccountType, string> = {
  ibkr: "XML (IBKR Flex Query)",
  schwab: "JSON files (Schwab Transactions)",
  manual: "",
  generic: "JSON or CSV (Trade Sensei Execution Format)",
  snaptrade: "",
};

// ── Helpers ──────────────────────────────────────────────────────────────────

/** SnapTrade refreshes daily with a one-day lag, so overlap the last sync by 3 days. */
const SNAPTRADE_OVERLAP_DAYS = 3;

/** `YYYY-MM-DD` of `lastSyncAt` minus the overlap, or "" (= full history) when never synced. */
export function snaptradePrefillDate(lastSyncAt: string | null | undefined): string {
  if (!lastSyncAt) return "";
  const parsed = new Date(lastSyncAt);
  if (Number.isNaN(parsed.getTime())) return "";
  parsed.setUTCDate(parsed.getUTCDate() - SNAPTRADE_OVERLAP_DAYS);
  return parsed.toISOString().slice(0, 10);
}

/** Returns the SnapTrade `{code, authorization_id}` detail of a 409, if the error carries one. */
function snaptradeExpiredDetail(error: unknown): { authorization_id: string | null } | null {
  if (!error || typeof error !== "object") return null;
  const detail = (error as { detail?: unknown }).detail;
  if (!detail || typeof detail !== "object") return null;
  const d = detail as { code?: unknown; authorization_id?: unknown };
  if (d.code !== SNAPTRADE_AUTHORIZATION_EXPIRED) return null;
  return { authorization_id: typeof d.authorization_id === "string" ? d.authorization_id : null };
}

/** True when the 409 `detail` carries the Schwab token-service re-authorization code. */
function isSchwabTokenServiceReauth(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const detail = (error as { detail?: unknown }).detail;
  if (!detail || typeof detail !== "object") return false;
  return (detail as { code?: unknown }).code === "SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED";
}

function getTodayYYYYMMDD(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}${m}${day}`;
}

function getYTDFromDate(): string {
  const year = new Date().getFullYear();
  return `${year}0101`;
}

function toYYYYMMDD(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}${m}${day}`;
}

/** Compute the number of days between a YYYYMMDD start date and today. */
function computeDaysFromFromDate(fromDateStr: string): number {
  if (!/^\d{8}$/.test(fromDateStr)) return 30;
  const y = parseInt(fromDateStr.slice(0, 4), 10);
  const m = parseInt(fromDateStr.slice(4, 6), 10) - 1;
  const d = parseInt(fromDateStr.slice(6, 8), 10);
  const start = new Date(y, m, d);
  if (isNaN(start.getTime())) return 30;
  const msInDay = 86_400_000;
  return Math.max(1, Math.ceil((Date.now() - start.getTime()) / msInDay));
}

// ── Main component ────────────────────────────────────────────────────────────

export function ImportForm() {
  const qc = useQueryClient();
  const [accountId, setAccountId] = useState<string>("");
  const [activeTab, setActiveTab] = useState<"sync" | "upload">("sync");

  // ── File-queue state ──
  const [queuedFiles, setQueuedFiles] = useState<QueuedFile[]>([]);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [isQueueRunning, setIsQueueRunning] = useState(false);
  const [queueDone, setQueueDone] = useState(false);
  const abortRef = useRef(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // ── API Sync state ──
  const [syncResult, setSyncResult] = useState<BrokerSyncResult | null>(null);

  // ── Overwrite manually-edited trades flag ──
  const [overwriteManuallyEdited, setOverwriteManuallyEdited] = useState(false);

  // ── Flex date-range state ──
  const [flexPreset, setFlexPreset] = useState<FlexFromDatePreset>("ytd");
  const [flexCustomDate, setFlexCustomDate] = useState<string>(getYTDFromDate());
  const [snaptradeFrom, setSnaptradeFrom] = useState<string>("");
  const [saveSettingsLabel, setSaveSettingsLabel] = useState<"save" | "saving" | "saved">("save");

  const portfolioId = usePortfolioStore((state) => state.activePortfolioId);
  const { data: accounts, isLoading: loadingAccounts } = useAccounts(portfolioId ?? undefined);
  const updateAccount = useUpdateAccount(accountId);
  const portalUrl = useSnapTradePortalUrl(portfolioId ?? undefined);

  const selectedAccount = accounts?.find((a) => a.id === accountId) ?? null;
  const accountType: AccountType | null = selectedAccount?.type ?? null;

  // Pre-fill Flex settings from account settings when account changes
  const handleAccountChange = useCallback((id: string) => {
    setAccountId(id);
    setQueuedFiles([]);
    setQueueDone(false);
    setSyncResult(null);
    setOverwriteManuallyEdited(false);
    abortRef.current = false;

    const acc = accounts?.find((a) => a.id === id);
    setSnaptradeFrom(snaptradePrefillDate(acc?.settings?.snaptrade_last_sync_at));
    // Default to sync tab when API keys exist, otherwise upload
    setActiveTab(acc?.has_api_keys ? "sync" : "upload");
    if (acc?.settings) {
      setFlexPreset(acc.settings.flex_from_date_preset ?? "ytd");
      setFlexCustomDate(acc.settings.flex_custom_from_date ?? getYTDFromDate());
    } else {
      setFlexPreset("ytd");
      setFlexCustomDate(getYTDFromDate());
    }
  }, [accounts]);

  // Auto-select the first account if there is exactly one active account
  useEffect(() => {
    if (accounts && !accountId) {
      const activeAccounts = accounts.filter((a) => a.is_active);
      if (activeAccounts.length === 1) {
        handleAccountChange(activeAccounts[0].id);
      }
    }
  }, [accounts, accountId, handleAccountChange]);

  const getFlexFromDate = (): string => {
    const today = new Date();
    if (flexPreset === "ytd") {
      return toYYYYMMDD(new Date(today.getFullYear(), 0, 1));
    }
    if (flexPreset === "mtd") {
      return toYYYYMMDD(new Date(today.getFullYear(), today.getMonth(), 1));
    }
    if (flexPreset.endsWith("d")) {
      const days = parseInt(flexPreset.replace("d", ""), 10);
      const d = new Date(today);
      d.setDate(d.getDate() - days);
      return toYYYYMMDD(d);
    }
    return flexCustomDate || toYYYYMMDD(new Date(today.getFullYear(), 0, 1));
  };

  // ── Save settings to account ──────────────────────────────────────────────
  const handleSaveSettings = async () => {
    if (!accountId) return;
    setSaveSettingsLabel("saving");
    await updateAccount.mutateAsync({
      settings: {
        sync_days: computeDaysFromFromDate(getFlexFromDate()),
        flex_from_date_preset: flexPreset,
        flex_custom_from_date: flexPreset === "custom" ? flexCustomDate : null,
      },
    });
    setSaveSettingsLabel("saved");
    setTimeout(() => setSaveSettingsLabel("save"), 2000);
  };

  // ── Sequential file upload queue ──────────────────────────────────────────
  const runQueue = useCallback(
    async (files: QueuedFile[], overwrite: boolean) => {
      setIsQueueRunning(true);
      abortRef.current = false;

      for (let i = 0; i < files.length; i++) {
        if (abortRef.current) break;

        setCurrentIndex(i);
        setQueuedFiles((prev) =>
          prev.map((f, idx) => (idx === i ? { ...f, status: "uploading" } : f))
        );

        const qf = files[i];
        try {
          const formData = new FormData();
          formData.append("account_id", accountId);
          formData.append("file", qf.file);
          if (overwrite) formData.append("overwrite_manually_edited", "true");

          const envelope = await multipartPost(`/api/v1/portfolios/${portfolioId}/imports/upload`, formData);
          const result = envelope.data;

          setQueuedFiles((prev) =>
            prev.map((f, idx) =>
              idx === i ? { ...f, status: "done", result } : f
            )
          );
        } catch (err) {
          const errorMsg = extractApiError(err, err instanceof Error ? err.message : "Upload failed.");
          setQueuedFiles((prev) =>
            prev.map((f, idx) =>
              idx === i ? { ...f, status: "error", error: errorMsg } : f
            )
          );
        }
      }

      setIsQueueRunning(false);
      setQueueDone(true);
      if (fileInputRef.current) fileInputRef.current.value = "";

      void qc.invalidateQueries({ queryKey: ["trades"] });
      void qc.invalidateQueries({ queryKey: ["metrics"] });
      void qc.invalidateQueries({ queryKey: ["tax"] });
      void qc.invalidateQueries({ queryKey: ["stats"] });
      void qc.invalidateQueries({ queryKey: ["accounts"] });
    },
    [accountId, qc]
  );

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    if (!files.length) return;
    const queued: QueuedFile[] = files.map((f) => ({ file: f, status: "pending" }));
    setQueuedFiles(queued);
    setQueueDone(false);
    setCurrentIndex(0);
  };

  const handleStartUpload = () => {
    if (!queuedFiles.length || !accountType) return;
    runQueue(queuedFiles, overwriteManuallyEdited);
  };

  const handleAbort = () => {
    abortRef.current = true;
  };

  const handleReset = () => {
    setQueuedFiles([]);
    setQueueDone(false);
    setCurrentIndex(0);
    abortRef.current = false;
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  // ── API Sync mutation ─────────────────────────────────────────────────────
  const {
    mutate: syncAccount,
    isPending: isSyncing,
    error: syncError,
  } = useMutation<BrokerSyncResult, Error, void>({
    mutationFn: async () => {
      const cap = selectedAccount ? capabilityFor(selectedAccount.type) : null;
      const fromDateStr = getFlexFromDate();
      const days = computeDaysFromFromDate(fromDateStr);
      const isSnaptrade = selectedAccount?.type === "snaptrade";
      const { data: syncData, error: syncErr } = await syncAccountApiV1BrokerSyncAccountIdPost({
        client,
        path: { account_id: accountId },
        query: {
          ...(isSnaptrade ? {} : { days }),
          // SnapTrade: an empty date means full history, so from_date is omitted entirely.
          ...(isSnaptrade && snaptradeFrom ? { from_date: snaptradeFrom.replace(/-/g, "") } : {}),
          ...(!isSnaptrade && cap?.syncParam.kind === "fromDate" ? { from_date: getFlexFromDate() } : {}),
          ...(overwriteManuallyEdited ? { overwrite_manually_edited: true } : {})
        }
      });
      if (syncErr || !syncData) throw syncErr ?? new Error("Sync failed");
      return {
        ...syncData.data,
        errors: syncData.data.errors ?? [],
      } as BrokerSyncResult;
    },
    onSuccess: (data) => {
      setSyncResult(data);
      void qc.invalidateQueries({ queryKey: ["trades"] });
      void qc.invalidateQueries({ queryKey: ["metrics"] });
      void qc.invalidateQueries({ queryKey: ["tax"] });
      void qc.invalidateQueries({ queryKey: ["stats"] });
    },
    // A failed sync is recorded too, so the account status changes either way.
    onSettled: () => void qc.invalidateQueries({ queryKey: ["accounts"] }),
  });

  const expiredDetail = snaptradeExpiredDetail(syncError);

  const handleReconnect = async () => {
    const authorizationId = expiredDetail?.authorization_id ?? selectedAccount?.snaptrade_link?.authorization_id ?? null;
    try {
      const url = await portalUrl.mutateAsync({ account_id: accountId, reconnect_authorization_id: authorizationId });
      openPortalInNewTab(url);
    } catch {
      /* surfaced through portalUrl.error below */
    }
  };

  const schwabReauthRequired = isSchwabTokenServiceReauth(syncError);

  const syncErrorMsg = (() => {
    if (!syncError) return null;
    return extractApiError(syncError, "Sync failed.");
  })();

  // ── Derived state ─────────────────────────────────────────────────────────
  const hasFiles = queuedFiles.length > 0;
  const allFilesDone = hasFiles && queuedFiles.every((f) => f.status === "done" || f.status === "error");
  const canStartUpload = hasFiles && !isQueueRunning && !allFilesDone;

  return (
    <div className="space-y-6">
      {/* Step 1: Account selection */}
      <div className="solid-card p-6 space-y-3">
        <div>
          <h2 className="text-sm font-semibold text-foreground">
            Step 1 — Select Account
          </h2>
          <p className="text-xs text-muted-foreground mt-0.5">
            Choose the trading account you want to import trades into.
          </p>
        </div>

        {loadingAccounts ? (
          <div className="flex items-center gap-2 text-muted-foreground text-sm">
            <Spinner size="sm" /> Loading accounts…
          </div>
        ) : (
          <div className="space-y-1.5">
            <label htmlFor="import-account-select" className="block text-xs font-medium text-foreground">
              Trading account
            </label>
            <select
              id="import-account-select"
              value={accountId}
              onChange={(e) => handleAccountChange(e.target.value)}
              className="w-full max-w-full truncate px-3 py-2 bg-secondary border border-border rounded-md text-foreground text-sm focus:outline-none focus:ring-2 focus:ring-primary"
            >
              <option value="">— Select an account —</option>
              {(accounts ?? [])
                .filter((a) => a.is_active)
                .map((acc) => (
                  <option key={acc.id} value={acc.id}>
                    {acc.name} ({TYPE_LABEL[acc.type]})
                  </option>
                ))}
            </select>
          </div>
        )}
      </div>

      {/* Step 2: Import options — tabs for sync / file upload */}
      {selectedAccount && (
        <div className="space-y-4">
          <h2 className="text-sm font-semibold text-foreground">
            Step 2 — Import Trades
          </h2>

          {/* Tabs (only when both methods are available: broker + API keys) */}
          {(accountType === "schwab" || accountType === "ibkr") && selectedAccount.has_api_keys ? (
            <div className="space-y-4">
              <div className="flex gap-1 border-b border-border" role="tablist">
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "sync"}
                  onClick={() => setActiveTab("sync")}
                  className={[
                    "px-4 py-2 text-sm font-medium transition-colors border-b-2 -mb-px",
                    activeTab === "sync"
                      ? "border-primary text-primary"
                      : "border-transparent text-muted-foreground hover:text-foreground",
                  ].join(" ")}
                >
                  Sync via API
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "upload"}
                  onClick={() => setActiveTab("upload")}
                  className={[
                    "px-4 py-2 text-sm font-medium transition-colors border-b-2 -mb-px",
                    activeTab === "upload"
                      ? "border-primary text-primary"
                      : "border-transparent text-muted-foreground hover:text-foreground",
                  ].join(" ")}
                >
                  Upload Files
                </button>
              </div>

              {activeTab === "sync" ? (
                <div className="solid-card p-6 space-y-4">
                  <div>
                    <h3 className="text-sm font-semibold text-foreground">
                      Sync via API
                    </h3>
                    <p className="text-xs text-muted-foreground mt-0.5">
                      Fetch recent trades directly from {TYPE_LABEL[accountType]}.
                    </p>
                  </div>

                  {!syncResult && (
                    <div className="space-y-4">
                      <div className="space-y-2">
                        <p className="text-xs font-medium text-muted-foreground">
                          Import date range
                        </p>
                      <ImportDateRange
                        capability={capabilityFor(selectedAccount.type)}
                        preset={flexPreset}
                        customFromDate={flexCustomDate}
                        onPresetChange={setFlexPreset}
                        onCustomFromDateChange={setFlexCustomDate}
                        disabled={isSyncing}
                      />
                      </div>

                      {/* Save settings button */}
                      <button
                        type="button"
                        onClick={handleSaveSettings}
                        disabled={isSyncing || saveSettingsLabel === "saving"}
                        className="text-xs text-primary hover:text-primary disabled:opacity-50 underline underline-offset-2"
                      >
                        {saveSettingsLabel === "saving"
                          ? "Saving…"
                          : saveSettingsLabel === "saved"
                          ? "✓ Saved as default"
                          : "Save as default for this account"}
                      </button>

                      {/* Overwrite user modifications */}
                      <label className="flex gap-2 cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={overwriteManuallyEdited}
                          onChange={(e) => setOverwriteManuallyEdited(e.target.checked)}
                          disabled={isSyncing}
                          className="w-4 h-4 rounded border-border accent-primary"
                        />
                        <span className="text-xs text-muted-foreground">
                          Overwrite user modifications
                          <span className="block text-[11px] text-muted-foreground/70 mt-0.5">
                            Manually edited trades and edited execution legs will be replaced by broker data.
                          </span>
                        </span>
                      </label>
                    </div>
                  )}

                  {syncErrorMsg && (
                    <p
                      className="text-sm text-danger surface-danger border rounded-md px-3 py-2"
                      data-testid={schwabReauthRequired ? "schwab-token-service-reauth" : undefined}
                    >
                      {syncErrorMsg}
                    </p>
                  )}

                  {syncResult ? (
                    <SyncResultPanel result={syncResult} onReset={() => setSyncResult(null)} />
                  ) : (
                    <button
                      type="button"
                      disabled={isSyncing}
                      onClick={() => syncAccount()}
                      className="flex items-center gap-2 px-5 py-2.5 bg-primary hover:bg-primary/90 disabled:opacity-60 disabled:cursor-not-allowed text-primary-foreground font-medium rounded-md text-sm transition-colors"
                    >
                      {isSyncing && <Spinner size="sm" />}
                      {isSyncing ? "Syncing…" : `Sync ${TYPE_LABEL[accountType]} Trades`}
                    </button>
                  )}
                </div>
              ) : (
                <FileUploadCard
                  accountType={accountType}
                  queuedFiles={queuedFiles}
                  currentIndex={currentIndex}
                  isQueueRunning={isQueueRunning}
                  queueDone={queueDone}
                  allFilesDone={allFilesDone}
                  canStartUpload={canStartUpload}
                  hasFiles={hasFiles}
                  overwriteManuallyEdited={overwriteManuallyEdited}
                  setOverwriteManuallyEdited={setOverwriteManuallyEdited}
                  fileInputRef={fileInputRef}
                  handleFileChange={handleFileChange}
                  handleStartUpload={handleStartUpload}
                  handleAbort={handleAbort}
                  handleReset={handleReset}
                />
              )}
            </div>
          ) : (accountType === "ibkr" || accountType === "schwab") ? (
            /* Broker account without API keys — only show upload */
            <div className="solid-card p-6 space-y-4">
              <div className="flex items-start gap-2 surface-caution rounded-md px-4 py-3">
                <span className="text-warning text-sm leading-relaxed">
                  ⚠ No API credentials stored for this {TYPE_LABEL[accountType]} account. Add them in Settings → Accounts to enable API sync, or upload files below.
                </span>
              </div>
              <FileUploadCard
                accountType={accountType}
                queuedFiles={queuedFiles}
                currentIndex={currentIndex}
                isQueueRunning={isQueueRunning}
                queueDone={queueDone}
                allFilesDone={allFilesDone}
                canStartUpload={canStartUpload}
                hasFiles={hasFiles}
                overwriteManuallyEdited={overwriteManuallyEdited}
                setOverwriteManuallyEdited={setOverwriteManuallyEdited}
                fileInputRef={fileInputRef}
                handleFileChange={handleFileChange}
                handleStartUpload={handleStartUpload}
                handleAbort={handleAbort}
                handleReset={handleReset}
              />
            </div>
          ) : accountType === "snaptrade" ? (
            <div className="solid-card p-6 space-y-4" data-testid="snaptrade-sync-card">
              <div>
                <h3 className="text-sm font-semibold text-foreground">Sync via SnapTrade</h3>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Fetch trades from the linked brokerage account. SnapTrade refreshes once a day, with a one-day delay.
                </p>
              </div>

              {!selectedAccount.snaptrade_link || !selectedAccount.has_api_keys ? (
                <div className="flex items-start gap-2 surface-caution rounded-md px-4 py-3" data-testid="snaptrade-unlinked-warning">
                  <span className="text-warning text-sm leading-relaxed">
                    ⚠ This SnapTrade account has no stored keys or is not linked to a brokerage sub-account. Open
                    Settings → Accounts to add the keys and link a sub-account.
                  </span>
                </div>
              ) : (
                <>
                  {!syncResult && (
                    <div className="space-y-3">
                      <div className="space-y-1">
                        <label htmlFor="snaptrade-from-date" className="block text-xs font-medium text-muted-foreground">
                          Start date (optional)
                        </label>
                        <input
                          id="snaptrade-from-date"
                          type="date"
                          value={snaptradeFrom}
                          onChange={(e) => setSnaptradeFrom(e.target.value)}
                          disabled={isSyncing}
                          className="px-3 py-2 bg-secondary border border-border rounded-md text-foreground text-sm font-mono tabular-nums focus:outline-none focus:ring-2 focus:ring-primary"
                          data-testid="snaptrade-from-date"
                        />
                        <p className="text-[11px] text-muted-foreground">
                          {snaptradeFrom
                            ? "Prefilled from the last sync minus 3 days. Clear the field to re-sync the full history."
                            : "Empty = full available history. Recommended for the first sync."}
                        </p>
                      </div>
                      <label className="flex gap-2 cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={overwriteManuallyEdited}
                          onChange={(e) => setOverwriteManuallyEdited(e.target.checked)}
                          disabled={isSyncing}
                          className="w-4 h-4 rounded border-border accent-primary"
                        />
                        <span className="text-xs text-muted-foreground">Overwrite user modifications</span>
                      </label>
                    </div>
                  )}

                  {expiredDetail ? (
                    <div className="space-y-2 border border-dashed border-warning rounded-md px-4 py-3" data-testid="snaptrade-expired-callout">
                      <p className="text-sm text-warning">
                        The brokerage connection expired or was disabled. Reconnect it, then retry the sync.
                      </p>
                      <button
                        type="button"
                        onClick={() => void handleReconnect()}
                        disabled={portalUrl.isPending}
                        className="px-3 py-1.5 bg-primary hover:bg-primary/90 text-primary-foreground text-xs font-medium rounded-md disabled:opacity-60"
                        data-testid="snaptrade-reconnect-brokerage"
                      >
                        Reconnect brokerage
                      </button>
                      {portalUrl.error && (
                        <p className="text-xs text-danger" data-testid="snaptrade-reconnect-error">
                          {extractApiError(portalUrl.error, "Failed to open reconnect portal.")}
                        </p>
                      )}
                      <p className="text-[11px] text-muted-foreground">
                        The portal opens in a new tab. Close it when done and click &ldquo;Sync SnapTrade Trades&rdquo; again.
                      </p>
                    </div>
                  ) : (
                    syncErrorMsg && (
                      <p className="text-sm text-danger surface-danger border rounded-md px-3 py-2">{syncErrorMsg}</p>
                    )
                  )}

                  {syncResult ? (
                    <SyncResultPanel result={syncResult} onReset={() => setSyncResult(null)} />
                  ) : (
                    <button
                      type="button"
                      disabled={isSyncing}
                      onClick={() => syncAccount()}
                      className="flex items-center gap-2 px-5 py-2.5 bg-primary hover:bg-primary/90 disabled:opacity-60 disabled:cursor-not-allowed text-primary-foreground font-medium rounded-md text-sm transition-colors"
                      data-testid="snaptrade-sync-button"
                    >
                      {isSyncing && <Spinner size="sm" />}
                      {isSyncing ? "Syncing…" : "Sync SnapTrade Trades"}
                    </button>
                  )}
                </>
              )}
            </div>
          ) : accountType === "generic" && portfolioId ? (
            <GenericImportCard key={accountId} portfolioId={portfolioId} accountId={accountId} />
          ) : null}
        </div>
      )}
    </div>
  );
}

// ── Sub-components ──────────────────────────────────────────────────────────────

interface FileUploadCardProps {
  accountType: AccountType;
  queuedFiles: QueuedFile[];
  currentIndex: number;
  isQueueRunning: boolean;
  queueDone: boolean;
  allFilesDone: boolean;
  canStartUpload: boolean;
  hasFiles: boolean;
  overwriteManuallyEdited: boolean;
  setOverwriteManuallyEdited: (v: boolean) => void;
  fileInputRef: React.RefObject<HTMLInputElement>;
  handleFileChange: (e: React.ChangeEvent<HTMLInputElement>) => void;
  handleStartUpload: () => void;
  handleAbort: () => void;
  handleReset: () => void;
}

function FileUploadCard({
  accountType,
  queuedFiles,
  currentIndex,
  isQueueRunning,
  queueDone,
  allFilesDone,
  canStartUpload,
  hasFiles,
  overwriteManuallyEdited,
  setOverwriteManuallyEdited,
  fileInputRef,
  handleFileChange,
  handleStartUpload,
  handleAbort,
  handleReset,
}: FileUploadCardProps) {
  return (
    <div className="solid-card p-6 space-y-4">
      <div>
        <h3 className="text-sm font-semibold text-foreground">
          Upload Files
        </h3>
        <p className="text-xs text-muted-foreground mt-0.5">
          Import from broker export files ({ACCOUNT_FORMAT_HINT[accountType]}).
        </p>
      </div>

      {/* File input — multi */}
      {!isQueueRunning && !queueDone && (
        <div className="space-y-2">
          <input
            ref={fileInputRef}
            id="file"
            type="file"
            multiple
            accept={ACCOUNT_ACCEPT[accountType]}
            onChange={handleFileChange}
            className="w-full text-muted-foreground text-sm file:mr-4 file:py-2 file:px-4 file:rounded-md file:border-0 file:bg-secondary file:text-foreground file:cursor-pointer hover:file:bg-muted file:font-medium"
          />
          {hasFiles && (
            <p className="text-xs text-muted-foreground">
              {queuedFiles.length} file{queuedFiles.length !== 1 ? "s" : ""} selected
            </p>
          )}
        </div>
      )}

      {/* Queue progress (while running) */}
      {(isQueueRunning || (hasFiles && !queueDone)) && !allFilesDone && (
        <FileQueue files={queuedFiles} currentIndex={currentIndex} />
      )}

      {/* Running: abort button */}
      {isQueueRunning && (
        <button
          type="button"
          onClick={handleAbort}
          className="text-xs text-danger hover:text-danger/80 underline"
        >
          Cancel remaining files
        </button>
      )}

      {/* Done: summary + reset */}
      {queueDone && (
        <div className="space-y-3">
          <FileQueue files={queuedFiles} currentIndex={currentIndex} />
          <FileQueueSummary files={queuedFiles} />
          <button
            type="button"
            onClick={handleReset}
            className="text-xs text-muted-foreground hover:text-foreground underline"
          >
            Import more files
          </button>
        </div>
      )}

      {/* Start button */}
      {canStartUpload && (
        <div className="space-y-3">
          <label className="flex items-center gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={overwriteManuallyEdited}
              onChange={(e) => setOverwriteManuallyEdited(e.target.checked)}
              className="w-4 h-4 rounded border-border accent-primary"
            />
            <span className="text-xs text-muted-foreground">
              Overwrite user modifications
              <span className="block text-[11px] text-muted-foreground/70 mt-0.5">
                Manually edited trades and edited execution legs will be replaced by broker data.
              </span>
            </span>
          </label>
          <button
            type="button"
            onClick={handleStartUpload}
            className="btn-primary px-5 py-2.5 disabled:opacity-60 disabled:cursor-not-allowed"
          >
            Import {queuedFiles.length} file{queuedFiles.length !== 1 ? "s" : ""}
          </button>
        </div>
      )}
    </div>
  );
}

function SyncResultPanel({
  result,
  onReset,
}: {
  result: BrokerSyncResult;
  onReset: () => void;
}) {
  const [isLogsOpen, setIsLogsOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const logsPanelId = "sync-result-logs";

  const activityLog = result.activity_log ?? [];
  const warnings = result.warnings ?? [];
  const logLines = [...activityLog, ...warnings];
  // Show the Logs section whenever there's anything to show — not just when new
  // trades were imported. A purely-reconciled sync (onto protected trades) has
  // zero new trades but may still have activity/warnings worth reviewing.
  const hasLogs = result.errors.length > 0 || logLines.length > 0;
  const protectedCount = result.trades_protected_reconciled ?? 0;

  const handleCopyLogs = () => {
    const logText = [
      ...result.errors.map((e) => `[ERROR] ${e}`),
      ...logLines.map((w) => `[INFO/PROTECTED] ${w}`)
    ].join('\n');
    
    navigator.clipboard.writeText(logText);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="space-y-6 animate-in fade-in slide-in-from-bottom-2 duration-300">
      {/* 1. Extended Metrics */}
      <div className="grid grid-cols-4 gap-4 p-4 bg-secondary/50 rounded-lg border border-border">
        <StatBox label="Imported" value={result.imported_count} color="text-success" />
        <StatBox label="Skipped" value={result.skipped_count} color="text-warning" />
        <StatBox label="Protected" value={protectedCount} color="text-primary" />
        <StatBox label="Errors" value={result.errors.length} color="text-danger" />
      </div>

      {/* 2. Expandable Logs Area */}
      {hasLogs && (
        <div className="border border-border rounded-lg overflow-hidden bg-background">
          <button
            onClick={() => setIsLogsOpen(!isLogsOpen)}
            aria-expanded={isLogsOpen}
            aria-controls={logsPanelId}
            className="w-full flex items-center justify-between p-3 bg-secondary/30 hover:bg-secondary/50 transition-colors text-sm font-medium text-foreground"
          >
            <span className="flex items-center gap-2">
              Sync Logs & Details
              <span className="px-2 py-0.5 rounded-full text-[10px] bg-primary/20 text-primary">
                {result.errors.length + logLines.length}
              </span>
            </span>
            {isLogsOpen ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
          </button>

        {isLogsOpen && (
          <div id={logsPanelId} className="relative border-t border-border p-4 bg-[color-mix(in_srgb,var(--foreground)_5%,transparent)]">
            {/* Copy Button */}
            <button
              onClick={handleCopyLogs}
              className="absolute top-3 right-3 p-1.5 rounded-md bg-secondary/80 hover:bg-secondary text-muted-foreground hover:text-foreground transition-colors flex items-center gap-1 text-xs"
              title="Copy to clipboard"
            >
              {copied ? <CheckCircle2 size={14} className="text-success" /> : <Copy size={14} />}
              <span aria-live="polite">{copied ? "Copied" : "Copy"}</span>
            </button>

            {/* Log Viewer */}
            <div className="space-y-2 font-mono text-[11px] max-h-64 overflow-y-auto pr-8 custom-scrollbar">
              {result.errors.map((e, i) => (
                <div key={`err-${i}`} className="text-danger flex items-start gap-2">
                  <span className="text-muted-foreground select-none">▶</span>
                  <span>{e}</span>
                </div>
              ))}
              {logLines.map((w, i) => (
                <ImportLogLine key={`log-${i}`} text={w} />
              ))}
            </div>
          </div>
        )}
      </div>
      )}

      <button
        type="button"
        onClick={onReset}
        className="text-sm font-medium text-muted-foreground hover:text-foreground underline underline-offset-4 transition-colors"
      >
        Start new sync
      </button>
    </div>
  );
}

function StatBox({ label, value, color }: { label: string; value: number; color: string }) {
  return (
    <div className="text-center">
      <p className={`text-2xl font-bold font-mono ${color}`}>{value}</p>
      <p className="text-xs text-muted-foreground mt-1">{label}</p>
    </div>
  );
}

// Helper referenced in handleAccountChange — alias kept for compatibility
