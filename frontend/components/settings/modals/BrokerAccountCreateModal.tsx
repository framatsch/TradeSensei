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

import { useState, useId, useMemo } from "react";
import { useQueryClient, useMutation } from "@tanstack/react-query";
import { X, Loader2, Eye, EyeOff } from "lucide-react";
import { toast } from "react-hot-toast";
import { client } from "@/lib/api/client.gen";
import { createAccountApiV1PortfoliosPortfolioIdAccountsPost } from "@/lib/api/index";
import { extractApiError } from "@/lib/apiErrors";
import type { AccountType } from "@/lib/types";
import type { AccountCreate } from "@/lib/api/types.gen";
import {
  useLinkSnapTradeAccount,
  useSnapTradeCredentialSources,
  type SnapTradeCredentialsInput,
} from "@/hooks/useSnapTradeLink";
import { SnapTradeLinkPicker } from "./SnapTradeLinkPicker";
import { SchwabTokenSourceSwitch } from "./SchwabTokenSourceSwitch";
import {
  SCHWAB_TOKEN_SOURCE_KEY,
  parseSchwabTokenSource,
  schwabCredentialPayload,
  schwabFieldsFor,
  type CredentialField,
} from "./schwabTokenSource";

const BROKER_TYPE_OPTIONS: { value: AccountType; label: string }[] = [
  { value: "manual", label: "Manual" },
  { value: "schwab", label: "Charles Schwab" },
  { value: "ibkr", label: "Interactive Brokers (IBKR)" },
  { value: "snaptrade", label: "SnapTrade (Schwab, IBKR, …)" },
  { value: "generic", label: "Other broker (generic file)" },
];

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

interface Props {
  portfolioId: string;
  portfolioName: string;
  onClose: () => void;
}

export function BrokerAccountCreateModal({ portfolioId, portfolioName, onClose }: Props) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [accountNumber, setAccountNumber] = useState("");
  const [type, setType] = useState<AccountType>("ibkr");
  const [credentials, setCredentials] = useState<Record<string, string>>({});
  const [syncStartDate, setSyncStartDate] = useState(`${new Date().getFullYear()}-01-01`);
  const [error, setError] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<"success" | "error" | null>(null);
  const [testMessage, setTestMessage] = useState("");
  const [testing, setTesting] = useState(false);
  const [showCredentials, setShowCredentials] = useState<Record<string, boolean>>({});
  const [credMode, setCredMode] = useState<"reuse" | "manual">("reuse");
  const [sourceId, setSourceId] = useState("");
  const [selectedSubId, setSelectedSubId] = useState("");
  // Set once the account exists; a retry after a failed link must not create a duplicate.
  const [createdAccountId, setCreatedAccountId] = useState<string | null>(null);
  const uid = useId();

  const isSnapTrade = type === "snaptrade";
  const sources = useSnapTradeCredentialSources(portfolioId, isSnapTrade);
  const linkMutation = useLinkSnapTradeAccount();
  const availableSources = useMemo(() => sources.data ?? [], [sources.data]);
  const reuse = isSnapTrade && availableSources.length > 0 && credMode === "reuse";
  const selectedSource = reuse ? (availableSources.find((src) => src.account_id === sourceId) ?? availableSources[0]) : null;
  const credentialsLocked = createdAccountId !== null;

  const snaptradeCredentials: SnapTradeCredentialsInput | null = useMemo(() => {
    if (selectedSource) return { account_id: selectedSource.account_id };
    const id = credentials["snaptrade_client_id"]?.trim();
    const key = credentials["snaptrade_consumer_key"]?.trim();
    return id && key ? { properties: { snaptrade_client_id: id, snaptrade_consumer_key: key } } : null;
  }, [selectedSource, credentials]);
  const pickerResetKey = selectedSource ? `reuse:${selectedSource.account_id}` : `manual:${credentials["snaptrade_client_id"] ?? ""}:${credentials["snaptrade_consumer_key"] ?? ""}`;

  const createMutation = useMutation({
    mutationFn: async () => {
      const filledCredentials = type === "schwab"
        ? schwabCredentialPayload(credentials)
        : Object.fromEntries(Object.entries(credentials).filter(([, v]) => v.trim() !== ""));
      const properties = Object.keys(filledCredentials).length > 0 ? filledCredentials : null;

      let accountId = createdAccountId;
      if (!accountId) {
        const payload: AccountCreate = {
          name: name.trim(),
          account_number: isSnapTrade ? undefined : accountNumber.trim() || undefined,
          type,
          properties: type === "generic" || selectedSource ? null : properties,
          ...(selectedSource ? { copy_credentials_from_account_id: selectedSource.account_id } : {}),
          portfolio_id: portfolioId,
          settings: type === "generic" || isSnapTrade ? undefined : {
          sync_days: 30,
          flex_from_date_preset: "ytd" as const,
          flex_custom_from_date: syncStartDate.replace(/-/g, ""),
          },
        };

        const { data, error: err } = await createAccountApiV1PortfoliosPortfolioIdAccountsPost({
          path: { portfolio_id: portfolioId },
          body: payload,
        });
        if (err || !data) throw err ?? new Error("Failed to create account");
        accountId = data.data.id;
        setCreatedAccountId(accountId);
      }

      if (isSnapTrade && selectedSubId) {
        await linkMutation.mutateAsync({ portfolioId, accountId, snaptradeAccountId: selectedSubId });
      }
      return accountId;
    },
    onSuccess: () => {
      toast.success("Account created");
      onClose();
    },
    onError: (err: unknown) => {
      setError(extractApiError(err, "Failed to create account"));
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["accounts", portfolioId] });
      qc.invalidateQueries({ queryKey: ["portfolios"] });
    },
  });

  const handleCredentialChange = (key: string, value: string) => {
    setCredentials((prev) => ({ ...prev, [key]: value }));
  };

  const handleTestConnection = async () => {
    setTesting(true);
    setTestResult(null);
    setTestMessage("");

    try {
      const credValues = type === "schwab"
        ? schwabCredentialPayload(credentials)
        : type !== "manual"
          ? Object.fromEntries(
              Object.entries(credentials).filter(([, v]) => v.trim() !== "")
            )
          : {};

      const { error: testErr } = await client.post<unknown, unknown, false>({
        url: `/api/v1/portfolios/${selectedSource?.portfolio_id ?? portfolioId}/accounts/test-connection`,
        body: selectedSource
          ? { type, account_id: selectedSource.account_id }
          : {
              type,
              properties: Object.keys(credValues).length > 0 ? credValues : null,
            },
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

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setError(null);
    createMutation.mutate();
  };

  const credentialFields =
    type === "schwab" ? schwabFieldsFor(parseSchwabTokenSource(credentials[SCHWAB_TOKEN_SOURCE_KEY]))
    : type !== "manual" && !reuse ? CREDENTIAL_FIELDS[type] : null;
  const canSubmit = name.trim().length > 0 && !createMutation.isPending;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 overflow-y-auto">
      <div className="panel-float max-w-md w-full p-6 space-y-5 animate-in fade-in zoom-in duration-200">
        <div className="flex items-center justify-between">
          <h3 className="text-lg font-semibold text-foreground">Create Broker Account</h3>
          <button
            onClick={onClose}
            className="p-1 text-muted-foreground hover:text-foreground rounded-md hover:bg-muted/50 transition-colors"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="inline-flex items-center px-3 py-1.5 bg-muted/50 border border-border rounded-md">
          <span className="text-sm text-muted-foreground">
            Target Portfolio: <span className="font-medium text-foreground">{portfolioName}</span>
          </span>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor={`${uid}-name`} className={LABEL_CLASS}>
              Display Name <span className="text-danger">*</span>
            </label>
            <input
              id={`${uid}-name`}
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="My IBKR Account"
              className={INPUT_CLASS}
              data-testid="account-name-input"
            />
          </div>

          <div>
            <label htmlFor={`${uid}-type`} className={LABEL_CLASS}>
              Broker Type
            </label>
            <select
              id={`${uid}-type`}
              value={type}
              onChange={(e) => {
                const option = BROKER_TYPE_OPTIONS.find((item) => item.value === e.target.value);
                if (!option) return;
                setType(option.value);
                setCredentials({});
                setTestResult(null);
                setSelectedSubId("");
              }}
              disabled={credentialsLocked}
              className={INPUT_CLASS}
              data-testid="broker-type-select"
            >
              {BROKER_TYPE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          {(type === "ibkr" || type === "schwab") && !isSnapTrade && (
            <div>
              <label htmlFor={`${uid}-account-number`} className={LABEL_CLASS}>
                Account Number
              </label>
              <input
                id={`${uid}-account-number`}
                type="text"
                value={accountNumber}
                onChange={(e) => setAccountNumber(e.target.value)}
                placeholder={type === "ibkr" ? "e.g. U1234567" : "e.g. 12345678"}
                className={INPUT_CLASS}
                data-testid="account-number-input"
              />
            </div>
          )}

          {isSnapTrade && (
            <div className="border border-border rounded-lg p-4 space-y-2">
              <p className="text-xs text-muted-foreground" data-testid="snaptrade-personal-key-hint">
                Use a free SnapTrade Personal key from the SnapTrade Dashboard. Personal keys are meant for your own
                accounts, i.e. a self-hosted instance. Data is refreshed daily with a one-day delay.
              </p>
              {availableSources.length > 0 && (
                <fieldset className="space-y-2" disabled={credentialsLocked}>
                  <legend className="text-xs font-semibold text-muted-foreground">API key</legend>
                  <label className="flex items-center gap-2 text-sm text-foreground">
                    <input
                      type="radio"
                      name={`${uid}-cred-mode`}
                      checked={credMode === "reuse"}
                      onChange={() => {
                        setCredMode("reuse");
                        setTestResult(null);
                      }}
                      data-testid="snaptrade-mode-reuse"
                    />
                    Reuse key from existing SnapTrade account
                  </label>
                  <label className="flex items-center gap-2 text-sm text-foreground">
                    <input
                      type="radio"
                      name={`${uid}-cred-mode`}
                      checked={credMode === "manual"}
                      onChange={() => {
                        setCredMode("manual");
                        setTestResult(null);
                      }}
                      data-testid="snaptrade-mode-manual"
                    />
                    Enter new API key
                  </label>
                  {reuse && (
                    <select
                      aria-label="Existing SnapTrade account"
                      value={selectedSource?.account_id ?? ""}
                      onChange={(e) => {
                        setSourceId(e.target.value);
                        setTestResult(null);
                      }}
                      className={INPUT_CLASS}
                      data-testid="snaptrade-source-select"
                    >
                      {availableSources.map((src) => (
                        <option key={src.account_id} value={src.account_id}>
                          {`${src.account_name} (${src.portfolio_name}) — ${src.client_id}${src.is_active ? "" : " (Inactive)"}`}
                        </option>
                      ))}
                    </select>
                  )}
                </fieldset>
              )}
            </div>
          )}

          {isSnapTrade && reuse && (
            <div className="border border-border rounded-lg p-4 space-y-3">
              <button
                type="button"
                onClick={handleTestConnection}
                disabled={testing}
                className="inline-flex items-center gap-2 px-3 py-1.5 text-xs font-medium border border-border rounded-md hover:bg-muted/50 disabled:opacity-50 transition-colors text-foreground"
                data-testid="test-connection-button"
              >
                {testing && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Test Connection
              </button>
              {testResult === "success" && (
                <p className="text-xs text-success" data-testid="test-connection-success">{testMessage}</p>
              )}
              {testResult === "error" && (
                <p className="text-xs text-danger" data-testid="test-connection-error">{testMessage}</p>
              )}
            </div>
          )}

          {credentialFields && (
            <div className="border border-border rounded-lg p-4 space-y-3">
              <div>
                <p className="text-xs font-semibold text-muted-foreground">API Credentials</p>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Credentials are encrypted before storage and never returned in plain text.
                </p>
              </div>
              {type === "schwab" && (
                <SchwabTokenSourceSwitch
                  value={credentials[SCHWAB_TOKEN_SOURCE_KEY]}
                  disabled={credentialsLocked}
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
                        disabled={credentialsLocked}
                        value={credentials[field.key] ?? ""}
                        onChange={(e) => handleCredentialChange(field.key, e.target.value)}
                        placeholder=""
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
                  data-testid="test-connection-button"
                >
                  {testing && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  Test Connection
                </button>
                {testResult === "success" && (
                  <p className="mt-2 text-xs text-success" data-testid="test-connection-success">
                    {testMessage}
                  </p>
                )}
                {testResult === "error" && (
                  <p className="mt-2 text-xs text-danger" data-testid="test-connection-error">
                    {testMessage}
                  </p>
                )}
              </div>
            </div>
          )}

          {isSnapTrade && (
            <div className="border border-border rounded-lg p-4">
              <SnapTradeLinkPicker
                portfolioId={selectedSource?.portfolio_id ?? portfolioId}
                credentials={snaptradeCredentials}
                resetKey={pickerResetKey}
                disabled={createMutation.isPending}
                selectedId={selectedSubId}
                onSelect={setSelectedSubId}
              />
            </div>
          )}

          {type === "manual" && (
            <div className="border border-border rounded-lg p-4">
              <p className="text-xs text-muted-foreground">No credentials required for manual accounts</p>
            </div>
          )}

          {type === "generic" && (
            <div className="border border-border rounded-lg p-4">
              <p className="text-xs text-muted-foreground">
                Import Trade Sensei execution files in JSON or CSV format. No credentials or API sync required.
              </p>
            </div>
          )}

          {type !== "generic" && !isSnapTrade && (
            <div className="border border-border rounded-lg p-4 space-y-3">
              <p className="text-xs font-semibold text-muted-foreground">Import Settings</p>
              <div>
                <label htmlFor={`${uid}-sync-date`} className={LABEL_CLASS}>
                  Sync Start Date
                </label>
                <input
                  id={`${uid}-sync-date`}
                  type="date"
                  value={syncStartDate}
                  onChange={(e) => setSyncStartDate(e.target.value)}
                  className={INPUT_CLASS}
                  data-testid="sync-start-date"
                />
              </div>
            </div>
          )}

          {error && (
            <p className="text-sm text-danger bg-danger/10 border border-danger/20 rounded-md px-3 py-2" data-testid="create-account-error">
              {error}
            </p>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              disabled={createMutation.isPending}
              className="px-4 py-2 text-sm font-medium bg-background text-foreground border border-border rounded-md hover:bg-muted disabled:opacity-50 transition-colors"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!canSubmit}
              className="px-4 py-2 text-sm font-medium bg-primary text-primary-foreground rounded-md hover:bg-primary/90 disabled:opacity-50 transition-colors"
              data-testid="submit-create-account"
            >
              {createMutation.isPending ? "Creating..." : credentialsLocked ? "Retry link" : "Create Account"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
