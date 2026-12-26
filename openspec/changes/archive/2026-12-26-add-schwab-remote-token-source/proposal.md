## Why

An operator who runs several services against the same Schwab app has a problem: every service runs its own OAuth login and refresh, and a new login revokes the refresh token another service holds for the same app. The other service then fails with `invalid_grant`. Creating one app per service does not solve it for everyone, because Schwab limits which API products a retail developer can spread over several apps. Refresh tokens also expire after a hard 7 days, so the app has to be re-authorized weekly, separately in every service.

An optional, external **Schwab token service** can own one OAuth login per Schwab app, plus the refresh and the expiry warnings. Services that use it become clients that only read a short-lived access token. This change lets a Trade Sensei Schwab account act as such a client. Without a token service, Trade Sensei keeps working on its own exactly as today.

## What Changes

- Add a **token source** to each Schwab broker account: `local` (today's behaviour, default) or `remote` (token service). The choice is per account, not global, because Trade Sensei is multi-user.
- The configuration handling stays the same as today. The account form gets one switch. Depending on it the user enters either the Schwab app key and secret (`local`) or the token-service URL and its API key (`remote`). The new values are ordinary account properties: stored Fernet-encrypted in `account_properties`, read back through the existing credentials endpoint and edited in the same masked fields with the same show/hide control.
- In `remote` mode Trade Sensei fetches the access token from the token service and authenticates with the account's API key. It stores no refresh token and needs no app secret for that account, and it never refreshes against Schwab itself.
- The access token is cached in process memory only, until shortly before `expires_at`. A cached token that is still valid is used through short token-service outages.
- Trade Sensei only reads from Schwab (transaction sync, test connection). On a Schwab 401 in remote mode it asks the token service for a forced refresh once and retries the read once. A second 401 is an error.
- When the token service reports `REAUTH_REQUIRED`, the sync or connection test fails with a clear message that tells the user to re-authorize at the token service. Recovery is automatic: the next attempt works once the token service is connected again. There is no background probe and no paused state.
- For an account whose token source is `remote`, the local OAuth actions (authorize, complete, callback, disconnect) answer `409 SCHWAB_TOKEN_SOURCE_REMOTE`. Locally stored tokens and app credentials are kept, so switching back to `local` works.
- The Schwab connection status shows the token source and, in remote mode, the state reported by the token service and the remaining days until the refresh token expires. Token values are never shown.
- The token-service URL is user-supplied. It must use `https` (plain `http` only for cluster-internal `.svc` hosts), may carry no credentials, query or fragment, and redirects are not followed. No operator setting is needed to use remote mode.
- No alert, notification or token-expiry metric in Trade Sensei for remote mode. The token service is the only place that warns about expiry.

## Capabilities

### New Capabilities

- `schwab-remote-token-source`: the per-account token-source switch, the token-service connection properties and their URL safeguard, the token-service client contract, caching and forced refresh, error handling, remote-mode behaviour of the local OAuth endpoints, and the extended connection status.

### Modified Capabilities

<!-- None at requirement level. The schwab-oauth-connect requirements keep applying unchanged to accounts whose token source is `local`. Behaviour for accounts whose token source is `remote` is specified as added requirements in the new capability. -->

## Non-goals

- Building the token service itself. It is a separate deployment with its own spec. This change only fixes the client contract Trade Sensei relies on (see `design.md`).
- Removing or changing local mode. It stays permanently and remains the default. Known local-mode defects are not fixed here.
- A global or per-user token-source setting. The switch exists per broker account only.
- Alerts, notifications, metrics or a background job for token expiry.
- Coordinating Schwab rate limits with other services of the same operator that use the same Schwab app.

## Impact

Backend:

- `backend/app/services/brokers/schwab/oauth.py` (`SchwabOAuth`): `get_valid_access_token` branches on the token source; `start_authorization`, `complete_connection`, `complete_callback` and `disconnect` refuse remote accounts; `get_status` reports the token source and the remote state.
- New `backend/app/services/brokers/schwab/token_service.py`: HTTP client for the token service (httpx), typed errors, URL validation, in-memory token cache with single-flight.
- `backend/app/services/brokers/schwab/adapter.py`: `SchwabRemoteSync.fetch` and `SchwabConnection.test` no longer require app key, app secret and stored tokens for remote accounts, and add the forced refresh with a single retry on a Schwab 401.
- `backend/app/utils/schwab_client.py` (`SchwabClient`): unchanged request code. It already calls Schwab with plain httpx and a bearer token, so no client library has to be adapted.
- `backend/app/core/constants.py`: property keys `schwab_token_source`, `schwab_token_service_url`, `schwab_token_service_api_key`; error codes `SCHWAB_TOKEN_SOURCE_REMOTE` and `SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED`.
- `backend/app/core/config.py`: `schwab_token_service_app_id`, `schwab_token_service_timeout_seconds`, `schwab_token_refresh_margin_seconds`.
- `backend/app/schemas/account.py` (`AccountCreate`, `AccountUpdate`): validation of the three new properties.
- `backend/app/schemas/broker.py` (`BrokerStatusResponse`): additive fields `token_source`, `token_service_state`, `refresh_token_expires_at`, `days_remaining`.
- `backend/app/core/exceptions.py`: new `SchwabTokenSourceRemoteError`; reuse of `BrokerReauthorizationRequiredError` and `UpstreamServiceUnavailableError`.
- `backend/app/api/v1/broker.py`: 409 mapping on `POST /broker/schwab/authorize/{account_id}`, `POST /broker/schwab/complete/{account_id}`, `GET /broker/schwab/callback` and `DELETE /broker/schwab/connect/{account_id}`.
- No database migration. `account_properties` already stores arbitrary encrypted keys.

Frontend:

- `frontend/components/settings/modals/BrokerAccountCreateModal.tsx` and `BrokerAccountEditModal.tsx` (`CREDENTIAL_FIELDS`): token-source switch and the two remote fields.
- `frontend/components/settings/modals/SchwabConnectSection.tsx`: remote status panel; the Connect, paste and Disconnect controls are hidden in remote mode.
- `frontend/lib/api/*.gen.ts`: regenerated from the OpenAPI document.

Other:

- `docs/dev-guide.md` and `docs/user-guide.md`: the new settings and the remote-mode setup.
- REST contract: additive response fields and new 409 responses only. No existing field or route changes.
- No new dependency. `httpx` is already used.
