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

import { useEffect, useState, useId } from "react";
import { useQueryClient, useMutation } from "@tanstack/react-query";
import { X, Loader2, AlertTriangle, Trash2, Eye, EyeOff, ChevronDown, ChevronRight } from "lucide-react";
import { toast } from "react-hot-toast";
import { client } from "@/lib/api/client.gen";
import { 
  updateAccountApiV1PortfoliosPortfolioIdAccountsAccountIdPatch, 
  deleteAccountApiV1PortfoliosPortfolioIdAccountsAccountIdDelete,
  getAccountCredentialsApiV1PortfoliosPortfolioIdAccountsAccountIdCredentialsGet
} from "@/lib/api/index";
import { extractApiError } from "@/lib/apiErrors";
import type { Account, AccountType } from "@/lib/types";
import type { AccountUpdate } from "@/lib/api/types.gen";
import { SchwabConnectSection } from "./SchwabConnectSection";
import { SnapTradeLinkSection } from "./SnapTradeLinkSection";
import { SchwabTokenSourceSwitch } from "./SchwabTokenSourceSwitch";
import {
  SCHWAB_TOKEN_SOURCE_KEY,
  parseSchwabTokenSource,
  schwabCredentialPayload,
  schwabFieldsFor,
  type CredentialField,
} from "./schwabTokenSource";
import { useClearAccountTrades } from "@/hooks/useAccounts";
import { AccountClearTradesModal } from "../../accounts/AccountClearTradesModal";

const BROKER_TYPE_LABELS: Record<string, string> = {
  ibkr: "IBKR",
  schwab: "Schwab",
  snaptrade: "SnapTrade",
  manual: "Manual",
  generic: "Other broker (generic file)",
};

const BROKER_TYPE_BADGES: Record<string, string> = {
  ibkr: "bg-[color-mix(in_srgb,var(--primary)_10%,transparent)] text-primary border border-[color-mix(in_srgb,var(--primary)_20%,transparent)]",
  schwab: "bg-[color-mix(in_srgb,var(--primary)_10%,transparent)] text-primary border border-[color-mix(in_srgb,var(--primary)_20%,transparent)]",
  snaptrade: "bg-[color-mix(in_srgb,var(--primary)_10%,transparent)] text-primary border border-[color-mix(in_srgb,var(--primary)_20%,transparent)]",
  manual: "bg-secondary text-muted-foreground border border-border",
  generic: "bg-secondary text-muted-foreground border border-border",
};

const CREDENTIAL_FIELDS: Record<Exclude<AccountType, "manual">, CredentialField[] | null> = {
  generic: null,
  snaptrade: [
    { key: "snaptrade_client_id", label: "Client ID" },
    { key: "snaptrade_consumer_key", label: "Consumer Key" },
  ],
  schwab: [
    { key: "schwab_app_key", label: "App Key" },
    { key: "schwab_app_secret", label: "App Secret" },
  ],
  ibkr: [
    { key: "ibkr_flex_token", label: "Flex Token" },
    { key: "ibkr_flex_query_id", label: "Flex Query ID" },
  ],
};

const INPUT_CLASS =
  "w-full px-3 py-2 bg-background border border-border rounded-md text-foreground text-sm focus:outline-none focus:ring-2 focus:ring-primary/50";
const LABEL_CLASS = "block text-xs font-medium text-muted-foreground mb-1";

const WEEKDAY_OPTIONS: ReadonlyArray<{ value: number; label: string }> = [
  { value: 0, label: "Mon" },
  { value: 1, label: "Tue" },
  { value: 2, label: "Wed" },
  { value: 3, label: "Thu" },
  { value: 4, label: "Fri" },
  { value: 5, label: "Sat" },
  { value: 6, label: "Sun" },
];

const LOOKBACK_OPTIONS = [2, 7, 14, 30] as const;

function getBrowserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

interface Props {
  account: Account;
  onClose: () => void;
}

export function BrokerAccountEditModal({ account, onClose }: Props) {
  const qc = useQueryClient();
  const [name, setName] = useState(account.name);
  const [accountNumber, setAccountNumber] = useState(account.account_number ?? "");
  const [credentials, setCredentials] = useState<Record<string, string>>({});
  // Until loaded, `credentials` is empty and a Schwab payload would fall back to the local token source.
  const [credentialsLoaded, setCredentialsLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<"success" | "error" | null>(null);
  const [testMessage, setTestMessage] = useState("");
  const [testing, setTesting] = useState(false);
  const [togglingActive, setTogglingActive] = useState(false);
  const [isActive, setIsActive] = useState(account.is_active);
  const [showDangerZone, setShowDangerZone] = useState(false);
  const [showCredentials, setShowCredentials] = useState<Record<string, boolean>>({});
  // Keys the backend stores but never returns (e.g. the SnapTrade consumer key).
  const [storedWriteOnlyKeys, setStoredWriteOnlyKeys] = useState<string[]>([]);
  
  const [confirmName, setConfirmName] = useState("");
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const [showClearTradesModal, setShowClearTradesModal] = useState(false);
  const { mutate: clearTrades, isPending: isClearing } = useClearAccountTrades();

  const supportsScheduledSync = account.type === "ibkr" || account.type === "schwab" || account.type === "snaptrade";
  const [scheduledSyncEnabled, setScheduledSyncEnabled] = useState(account.settings?.scheduled_sync_enabled ?? false);
  const [scheduledSyncTime, setScheduledSyncTime] = useState(account.settings?.scheduled_sync_time ?? "07:00");
  const [scheduledSyncWeekdays, setScheduledSyncWeekdays] = useState<number[]>(
    account.settings?.scheduled_sync_weekdays?.length ? [...account.settings.scheduled_sync_weekdays] : [0, 1, 2, 3, 4],
  );
  const [scheduledSyncTimezone, setScheduledSyncTimezone] = useState(
    account.settings?.scheduled_sync_timezone && account.settings.scheduled_sync_timezone !== "UTC"
      ? account.settings.scheduled_sync_timezone
      : getBrowserTimezone(),
  );
  const [scheduledSyncLookbackDays, setScheduledSyncLookbackDays] = useState(account.settings?.scheduled_sync_lookback_days ?? 7);
  const [showAdvancedSync, setShowAdvancedSync] = useState(false);
  const [scheduleDirty, setScheduleDirty] = useState(false);
  const [testingScheduleSwitch, setTestingScheduleSwitch] = useState(false);
  const [scheduleTestError, setScheduleTestError] = useState<string | null>(null);

  const uid = useId();

  const portfolioId = account.portfolio_id;

  useEffect(() => {
    let cancelled = false;
    if (!portfolioId || account.type === "manual" || account.type === "generic") {
      setCredentials({});
      setStoredWriteOnlyKeys([]);
      return;
    }

    const loadCredentials = async () => {
      const { data, error: fetchErr } = await getAccountCredentialsApiV1PortfoliosPortfolioIdAccountsAccountIdCredentialsGet({
        path: { portfolio_id: portfolioId, account_id: account.id }
      });

      if (cancelled) {
        return;
      }

      if (fetchErr || !data?.data?.properties) {
        setCredentials({});
        return;
      }

      setStoredWriteOnlyKeys(data.data.stored_write_only_keys ?? []);
      const normalized = Object.fromEntries(
        Object.entries(data.data.properties).map(([key, value]) => [key.toLowerCase(), value as string])
      );
      setCredentials(normalized);
      setCredentialsLoaded(true);
    };

    void loadCredentials();

    return () => {
      cancelled = true;
    };
  }, [account.id, account.type, portfolioId]);

  // Sends nothing for Schwab when the stored values are unknown and the user entered none.
  const editedSchwabCredentials = (): Record<string, string> =>
    credentialsLoaded || Object.keys(credentials).length > 0 ? schwabCredentialPayload(credentials) : {};

  const updateMutation = useMutation({
    mutationFn: async () => {
      const filledCredentials = account.type === "schwab"
        ? editedSchwabCredentials()
        : Object.fromEntries(Object.entries(credentials).filter(([, v]) => v.trim() !== ""));
      // SnapTrade takes the account number from the linked sub-account; never send it.
      const payload: AccountUpdate =
        account.type === "snaptrade"
          ? { name: name.trim() }
          : { name: name.trim(), account_number: accountNumber.trim() || null };
      if (account.type !== "generic" && Object.keys(filledCredentials).length > 0) {
        payload.properties = filledCredentials;
      }
      if (supportsScheduledSync && scheduleDirty) {
        payload.settings = {
          scheduled_sync_enabled: scheduledSyncEnabled,
          scheduled_sync_time: scheduledSyncTime,
          scheduled_sync_weekdays: scheduledSyncWeekdays,
          scheduled_sync_timezone: scheduledSyncTimezone,
          scheduled_sync_lookback_days: scheduledSyncLookbackDays,
        };
      }

      if (!portfolioId) throw new Error("Account must belong to a portfolio");

      const { data, error: err } = await updateAccountApiV1PortfoliosPortfolioIdAccountsAccountIdPatch({
        path: { 
          portfolio_id: portfolioId, 
          account_id: account.id 
        },
        body: payload,
      });
      if (err || !data) throw err ?? new Error("Failed to update account");
      return data;
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["accounts"] });
      // The token source may have changed, which changes what the Schwab status panel shows.
      qc.invalidateQueries({ queryKey: ["schwabStatus", account.id] });
      toast.success("Account updated");
      onClose();
    },
    onError: (err: unknown) => {
      setError(extractApiError(err, "Failed to update account"));
    },
  });

  const handleToggleActive = () => {
    if (!portfolioId) {
      toast.error("Account must belong to a portfolio");
      return;
    }
    setTogglingActive(true);

    updateAccountApiV1PortfoliosPortfolioIdAccountsAccountIdPatch({
      path: { portfolio_id: portfolioId, account_id: account.id },
      body: { is_active: !isActive },
    })
      .then(({ error: patchErr }) => {
        if (patchErr) throw patchErr;
        qc.invalidateQueries({ queryKey: ["accounts"] });
        qc.invalidateQueries({ queryKey: ["portfolios"] });
        
        setIsActive(!isActive);
        toast.success(!isActive ? "Account reactivated" : "Account deactivated");
      })
      .catch((patchErr: unknown) => {
        toast.error(extractApiError(patchErr, "Failed to update account status"));
      })
      .finally(() => {
        setTogglingActive(false);
      });
  };

  const buildTestConnectionBody = () => {
    const credValues = account.type === "schwab"
      ? editedSchwabCredentials()
      : account.type !== "manual"
        ? Object.fromEntries(
            Object.entries(credentials).filter(([, v]) => v.trim() !== "")
          )
        : {};
    return {
      type: account.type,
      properties: Object.keys(credValues).length > 0 ? credValues : null,
      account_id: account.id,
    };
  };

  const handleTestConnection = async () => {
    setTesting(true);
    setTestResult(null);
    setTestMessage("");

    try {
      const { error: testErr } = await client.post<unknown, unknown, false>({
        url: `/api/v1/portfolios/${portfolioId}/accounts/test-connection`,
        body: buildTestConnectionBody(),
      });

      if (testErr) {
        const status = typeof testErr === "object" && "status" in testErr ? testErr.status : undefined;
        if (status === 404 || status === 405) {
          setTestResult("error");
          setTestMessage("Connection test unavailable");
        } else {
          setTestResult("error");
          setTestMessage(extractApiError(testErr, "Connection test failed"));
        }
      } else {
        setTestResult("success");
        setTestMessage("Connection successful");
      }
    } catch {
      setTestResult("error");
      setTestMessage("Connection test failed");
    } finally {
      setTesting(false);
    }
  };

  const handleToggleScheduledSync = async () => {
    if (scheduledSyncEnabled) {
      // Pausing saves without running a connection test and retains schedule settings.
      setScheduledSyncEnabled(false);
      setScheduleTestError(null);
      setScheduleDirty(true);
      return;
    }

    setTestingScheduleSwitch(true);
    setScheduleTestError(null);
    try {
      const { error: testErr } = await client.post<unknown, unknown, false>({
        url: `/api/v1/portfolios/${portfolioId}/accounts/test-connection`,
        body: buildTestConnectionBody(),
      });
      if (testErr) {
        setScheduleTestError(extractApiError(testErr, "Connection test failed"));
        return;
      }
      setScheduledSyncTimezone(getBrowserTimezone());
      setScheduledSyncEnabled(true);
      setScheduleDirty(true);
    } catch {
      setScheduleTestError("Connection test failed");
    } finally {
      setTestingScheduleSwitch(false);
    }
  };

  const handleToggleWeekday = (day: number) => {
    setScheduledSyncWeekdays((prev) => {
      if (prev.includes(day)) {
        if (prev.length === 1) {
          return prev;
        }
        return prev.filter((item) => item !== day);
      }
      return [...prev, day].sort((a, b) => a - b);
    });
    setScheduleDirty(true);
  };

  const handleCredentialChange = (key: string, value: string) => {
    setCredentials((prev) => ({ ...prev, [key]: value }));
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setError(null);
    updateMutation.mutate();
  };

  const deleteMutation = useMutation({
    mutationFn: async () => {
      if (!portfolioId) throw new Error("Account must belong to a portfolio");
      const { error: err } = await deleteAccountApiV1PortfoliosPortfolioIdAccountsAccountIdDelete({
        path: {
          portfolio_id: portfolioId,
          account_id: account.id,
        },
      });
      if (err) throw err;
      return true;
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["accounts"] });
      qc.invalidateQueries({ queryKey: ["portfolios"] });
      toast.success("Account deleted");
      onClose();
    },
    onError: (err: unknown) => {
      setDeleteError(extractApiError(err, "Failed to delete account"));
    },
  });

  const handleDelete = () => {
    if (confirmName.trim() !== account.name) return;
    setDeleteError(null);
    deleteMutation.mutate();
  };



  const schwabTokenSource = parseSchwabTokenSource(credentials[SCHWAB_TOKEN_SOURCE_KEY]);
  const credentialFields = account.type === "schwab"
    ? schwabFieldsFor(schwabTokenSource)
    : account.type !== "manual" ? CREDENTIAL_FIELDS[account.type] : null;
  const brokerBadge = BROKER_TYPE_BADGES[account.type] || BROKER_TYPE_BADGES.manual;
  const canSubmit = name.trim().length > 0 && scheduledSyncTime !== "" && !testingScheduleSwitch && !updateMutation.isPending;
  const canDelete = confirmName.trim() === account.name && !deleteMutation.isPending;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 overflow-y-auto">
      <div className="panel-float max-w-md w-full max-h-[90vh] overflow-y-auto p-6 space-y-5 animate-in fade-in zoom-in duration-200">
        <div className="flex items-center justify-between">
          <h3 className="text-lg font-semibold text-foreground">Edit Account</h3>
          <button
            onClick={onClose}
            className="p-1 text-muted-foreground hover:text-foreground rounded-md hover:bg-muted/50 transition-colors"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor={`${uid}-name`} className={LABEL_CLASS}>
              Display Name
            </label>
            <input
              id={`${uid}-name`}
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              className={INPUT_CLASS}
              data-testid="edit-account-name-input"
            />
          </div>

          <div>
            <label className={LABEL_CLASS}>Broker Type</label>
            <span
              className={`inline-flex items-center px-3 py-1.5 rounded-md text-sm font-medium ${brokerBadge}`}
              data-testid="immutable-broker-type"
            >
              {BROKER_TYPE_LABELS[account.type] || "Manual"}
            </span>
          </div>

          {(account.type === "ibkr" || account.type === "schwab") && (
            <div>
              <label htmlFor={`${uid}-account-number`} className={LABEL_CLASS}>
                Account Number
              </label>
              <input
                id={`${uid}-account-number`}
                type="text"
                value={accountNumber}
                onChange={(e) => setAccountNumber(e.target.value)}
                placeholder={account.type === "ibkr" ? "e.g. U1234567" : "e.g. 12345678"}
                className={INPUT_CLASS}
                data-testid="edit-account-number-input"
              />
            </div>
          )}

          {credentialFields && (
            <div className="border border-border rounded-lg p-4 space-y-3">
              <div>
                <p className="text-xs font-semibold text-muted-foreground">API Credentials</p>
                <p className="text-xs text-muted-foreground mt-0.5">
                  {account.type === "snaptrade"
                    ? "The Consumer Key is write-only: leave it empty to keep the stored key."
                    : "Stored credentials are loaded for review and can be edited."}
                </p>
              </div>
              {account.type === "schwab" && (
                <SchwabTokenSourceSwitch
                  value={credentials[SCHWAB_TOKEN_SOURCE_KEY]}
                  onChange={(source) => {
                    handleCredentialChange(SCHWAB_TOKEN_SOURCE_KEY, source);
                    setTestResult(null);
                  }}
                />
              )}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {credentialFields.map((field) => (
                  <div key={field.key}>
                    <label htmlFor={`cred-${field.key}`} className={LABEL_CLASS}>
                      {field.label}
                    </label>
                    <div className="relative">
                      <input
                        id={`cred-${field.key}`}
                        type={showCredentials[field.key] ? "text" : "password"}
                        autoComplete="off"
                        value={credentials[field.key] ?? ""}
                        onChange={(e) => handleCredentialChange(field.key, e.target.value)}
                        placeholder={storedWriteOnlyKeys.includes(field.key) ? "stored" : ""}
                        className={`${INPUT_CLASS} pr-10`}
                        data-testid={`credential-${field.key}`}
                        aria-describedby={field.hint ? `cred-${field.key}-hint` : undefined}
                      />
                      <button
                        type="button"
                        onClick={() =>
                          setShowCredentials((prev) => ({
                            ...prev,
                            [field.key]: !prev[field.key],
                          }))
                        }
                        className="absolute inset-y-0 right-0 px-2 text-muted-foreground hover:text-foreground"
                        aria-label={showCredentials[field.key] ? `Hide ${field.label}` : `Show ${field.label}`}
                        data-testid={`toggle-credential-${field.key}`}
                      >
                        {showCredentials[field.key] ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                      </button>
                    </div>
                    {field.hint && (
                      <p id={`cred-${field.key}-hint`} className="mt-1 text-xs text-muted-foreground break-all">
                        {field.hint}
                      </p>
                    )}
                  </div>
                ))}
              </div>

              <div className="pt-1">
                <button
                  type="button"
                  onClick={handleTestConnection}
                  disabled={testing}
                  className="inline-flex items-center gap-2 px-3 py-1.5 text-xs font-medium border border-border rounded-md hover:bg-muted/50 disabled:opacity-50 transition-colors text-foreground"
                  data-testid="edit-test-connection-button"
                >
                  {testing && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  Test Connection
                </button>
                {testResult === "success" && (
                  <p className="mt-2 text-xs text-success" data-testid="edit-test-connection-success">
                    {testMessage}
                  </p>
                )}
                {testResult === "error" && (
                  <p className="mt-2 text-xs text-danger" data-testid="edit-test-connection-error">
                    {testMessage}
                  </p>
                )}
              </div>
            </div>
          )}

          {account.type === "schwab" && <SchwabConnectSection account={account} />}

          {account.type === "snaptrade" && <SnapTradeLinkSection account={account} />}

          {account.type === "generic" && (
            <p className="text-xs text-muted-foreground">
              Import Trade Sensei execution files in JSON or CSV format. No credentials or API sync required.
            </p>
          )}

          {supportsScheduledSync && (
            <div className="panel-sub p-4 space-y-3" data-testid="scheduled-sync-section">
              <div className="flex items-center justify-between gap-3">
                <div>
                  <p className="text-xs font-semibold text-foreground">Automatic Sync</p>
                  <p className="text-xs text-muted-foreground mt-0.5">
                    Runs once on each selected day without overriding manual edits.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={scheduledSyncEnabled}
                  aria-label="Automatic Sync"
                  disabled={testingScheduleSwitch}
                  onClick={() => void handleToggleScheduledSync()}
                  data-testid="scheduled-sync-switch"
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-semibold transition-colors disabled:opacity-50 ${
                    scheduledSyncEnabled ? "btn-selected" : "btn-secondary"
                  }`}
                >
                  {testingScheduleSwitch && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  {scheduledSyncEnabled ? "On" : "Off"}
                </button>
              </div>

              {scheduleTestError && (
                <p className="text-xs text-danger surface-danger rounded-md px-2.5 py-1.5" data-testid="scheduled-sync-error">
                  {scheduleTestError}
                </p>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor={`${uid}-sync-time`} className={LABEL_CLASS}>
                    Time
                  </label>
                  <input
                    id={`${uid}-sync-time`}
                    type="time"
                    value={scheduledSyncTime}
                    onChange={(e) => {
                      setScheduledSyncTime(e.target.value);
                      setScheduleDirty(true);
                    }}
                    className={`${INPUT_CLASS} font-mono tabular-nums`}
                    data-testid="scheduled-sync-time-input"
                  />
                </div>
                <div>
                  <span className={LABEL_CLASS}>Time zone</span>
                  <p className="px-3 py-2 rounded-md border border-border bg-background text-xs font-mono text-muted-foreground truncate">
                    {scheduledSyncTimezone}
                  </p>
                </div>
              </div>

              <div>
                <span className={LABEL_CLASS}>Weekdays</span>
                <div className="flex flex-wrap gap-1.5" data-testid="scheduled-sync-weekdays">
                  {WEEKDAY_OPTIONS.map((day) => {
                    const selected = scheduledSyncWeekdays.includes(day.value);
                    return (
                      <button
                        key={day.value}
                        type="button"
                        aria-pressed={selected}
                        onClick={() => handleToggleWeekday(day.value)}
                        data-testid={`scheduled-sync-weekday-${day.value}`}
                        className={`px-2.5 py-1 text-xs rounded-full transition-colors ${
                          selected ? "btn-selected" : "btn-secondary"
                        }`}
                      >
                        {day.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="pt-1 border-t border-border">
                <button
                  type="button"
                  aria-expanded={showAdvancedSync}
                  onClick={() => setShowAdvancedSync((prev) => !prev)}
                  data-testid="scheduled-sync-advanced-toggle"
                  className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground hover:text-foreground transition-colors"
                >
                  {showAdvancedSync ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                  Advanced options
                </button>
                {showAdvancedSync && (
                  <div className="mt-2.5 space-y-1.5" data-testid="scheduled-sync-advanced-panel">
                    <span className={LABEL_CLASS}>Lookback period</span>
                    <div className="flex flex-wrap gap-1.5">
                      {LOOKBACK_OPTIONS.map((days) => {
                        const selected = scheduledSyncLookbackDays === days;
                        return (
                          <button
                            key={days}
                            type="button"
                            aria-pressed={selected}
                            onClick={() => {
                              setScheduledSyncLookbackDays(days);
                              setScheduleDirty(true);
                            }}
                            data-testid={`scheduled-sync-lookback-${days}`}
                            className={`px-2.5 py-1 text-xs font-mono tabular-nums rounded-md transition-colors ${
                              selected ? "btn-selected" : "btn-secondary"
                            }`}
                          >
                            {days} days
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}

          <div className="border-t border-border pt-4 space-y-2">
            <p className="text-xs font-semibold text-muted-foreground">Status</p>
            {isActive ? (
              <div className="space-y-2">
                <span className="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium badge-positive">
                  Active
                </span>
                <button
                  type="button"
                  onClick={handleToggleActive}
                  disabled={togglingActive}
                  className="block text-sm text-danger hover:text-danger/80 transition-colors disabled:opacity-50"
                  data-testid="deactivate-button"
                >
                  {togglingActive ? "Deactivating..." : "Deactivate Account"}
                </button>
                <p className="text-xs text-muted-foreground">Stops data sync, but retains all historical trades</p>
              </div>
            ) : (
              <div className="space-y-2">
                <span className="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-secondary text-muted-foreground border border-border">
                  Inactive
                </span>
                <button
                  type="button"
                  onClick={handleToggleActive}
                  disabled={togglingActive}
                  className="block text-sm text-primary hover:text-primary/80 transition-colors disabled:opacity-50"
                  data-testid="reactivate-button"
                >
                  {togglingActive ? "Reactivating..." : "Reactivate Account"}
                </button>
              </div>
            )}
          </div>

          {error && (
            <p className="text-sm text-danger bg-danger/10 border border-danger/20 rounded-md px-3 py-2" data-testid="edit-account-error">
              {error}
            </p>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              disabled={updateMutation.isPending}
              className="px-4 py-2 text-sm font-medium bg-background text-foreground border border-border rounded-md hover:bg-muted disabled:opacity-50 transition-colors"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!canSubmit}
              className="px-4 py-2 text-sm font-medium bg-primary text-primary-foreground rounded-md hover:bg-primary/90 disabled:opacity-50 transition-colors"
              data-testid="save-edit-account"
            >
              {updateMutation.isPending ? "Saving..." : "Save Changes"}
            </button>
          </div>
        </form>

        <div className="border-t border-border pt-5">
          <button
            onClick={() => setShowDangerZone(!showDangerZone)}
            className="flex items-center gap-2 text-danger hover:text-danger/80 transition-colors text-sm font-semibold w-full text-left"
          >
            <AlertTriangle className="h-4 w-4" />
            {showDangerZone ? "Hide Danger Zone" : "Show Danger Zone"}
          </button>

          {showDangerZone && (
            <div className="mt-4 bg-danger/5 border border-danger/20 rounded-md p-4 space-y-5 animate-in fade-in slide-in-from-top-2 duration-200" data-testid="account-danger-zone">

              {/* Clear all trades */}
              <div className="space-y-3">
                <div>
                  <p className="text-sm font-medium text-danger">Clear All Trades</p>
                  <p className="text-xs text-muted-foreground mt-1">
                    Permanently deletes all trades, executions, and broker raw transactions for this account. The account itself remains. This cannot be undone.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setShowClearTradesModal(true)}
                  className="inline-flex items-center gap-2 px-4 py-2 text-sm font-medium bg-danger text-destructive-foreground rounded-md hover:bg-danger/90 transition-colors"
                  data-testid="open-clear-trades-modal"
                >
                  <Trash2 className="h-4 w-4" />
                  Clear All Trades
                </button>
              </div>

              {/* Divider */}
              <div className="border-t border-danger/20" />

              {/* Delete account */}
              <div className="space-y-3">
                <p className="text-sm text-danger">
                  This will permanently delete this account, all associated trades, and cash transactions. This action cannot be undone.
                </p>

                <div className="space-y-1.5">
                  <label className="text-sm text-foreground font-medium">
                    Type <span className="font-bold text-danger select-none">{account.name}</span> to confirm:
                  </label>
                  <input
                    type="text"
                    value={confirmName}
                    onChange={(e) => setConfirmName(e.target.value)}
                    disabled={deleteMutation.isPending}
                    placeholder={account.name}
                    className="w-full bg-background border border-border rounded-md px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-danger text-foreground"
                    data-testid="delete-confirm-input"
                  />
                </div>

                {deleteError && (
                  <p className="text-sm text-danger bg-danger/10 border border-danger/20 rounded-md px-3 py-2" data-testid="delete-error">
                    {deleteError}
                  </p>
                )}

                <button
                  onClick={handleDelete}
                  disabled={!canDelete}
                  className="inline-flex items-center gap-2 px-4 py-2 text-sm font-medium bg-danger text-destructive-foreground rounded-md hover:bg-danger/90 disabled:opacity-50 transition-colors"
                  data-testid="delete-account-button"
                >
                  <Trash2 className="h-4 w-4" />
                  {deleteMutation.isPending ? "Deleting..." : "Delete Account"}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>

      {showClearTradesModal && (
        <AccountClearTradesModal
          account={account}
          onClose={() => setShowClearTradesModal(false)}
          onClearTrades={(accountId) => {
            clearTrades(accountId, {
              onSuccess: (result) => {
                setShowClearTradesModal(false);
                toast.success(
                  `Cleared ${result.trades_deleted} trades and ${result.executions_deleted} executions.`,
                );
                onClose();
              },
              onError: (err: unknown) => {
                toast.error(extractApiError(err, "Failed to clear trades"));
              }
            });
          }}
          isClearing={isClearing}
        />
      )}
    </div>
  );
}
