## Context

A Schwab broker account in Trade Sensei stores its credentials as Fernet-encrypted rows in `account_properties`: `schwab_app_key` and `schwab_app_secret` entered by the user, and `SCHWAB_ACCESS_TOKEN`, `SCHWAB_REFRESH_TOKEN` and `SCHWAB_TOKEN_EXPIRES_AT` written by the OAuth flow. `SchwabOAuth.get_valid_access_token` (`backend/app/services/brokers/schwab/oauth.py`) returns the stored access token or refreshes it against Schwab and writes the rotated values back.

Two code paths call Schwab, both read-only and both on demand: `SchwabRemoteSync.fetch` (transaction sync, `POST /api/v1/broker/sync/{account_id}`) and `SchwabConnection.test` (test connection). Both use `SchwabClient` (`backend/app/utils/schwab_client.py`), which is plain httpx with an `Authorization: Bearer` header. There is no Schwab client library, no background token job, no paused state, no webhook and no metrics endpoint.

The user edits the credentials in the account modals. The edit modal loads the stored values through `GET /api/v1/portfolios/{portfolio_id}/accounts/{account_id}/credentials` into masked inputs with a show/hide control and saves changed values through the account `PATCH`. The IBKR Flex token is handled the same way.

Trade Sensei is multi-user and has no admin role. Any user can create a Schwab account and enter credentials for it.

An operator may run other services with the same OAuth flow against the same Schwab app. This change lets a Trade Sensei account optionally act as a client of a shared **Schwab token service**. That service is a separate deployment with its own login UI for the human re-authorization.

## Token service contract (client view)

This is the contract Trade Sensei depends on. The token service's own spec is authoritative. If the two diverge, Trade Sensei follows the token-service spec, and this section is updated in the same change.

The token service manages one OAuth login per **Schwab app**. Each app has its own `app_id`. The usual setup is a single app subscribed to both API products (Market Data, and Accounts and Trading), with the `app_id` `default`. An operator may register more apps, for example one per product.

All endpoints require `Authorization: Bearer <service-api-key>`. Each client service has its own key, so one key can be revoked without affecting the others. Each key is bound to the `app_id`s it may read; a Trade Sensei key is bound to the app it reads. The token service enforces this binding on every route and answers 403 `APP_NOT_ALLOWED` otherwise. Responses never contain the refresh token or the app secret.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/schwab/apps/{app_id}/access-token` | Current access token of that app. The service refreshes it first when less than its own margin remains. |
| `POST` | `/v1/schwab/apps/{app_id}/access-token/refresh` | Force one refresh. Used after Schwab answered 401 for a token the service considered valid. Idempotent per rejected token, see below. The service rate-limits this route. |
| `GET` | `/v1/schwab/apps/{app_id}/status` | Connection state of that app without token values. |

Trade Sensei takes the `app_id` from the account URL (`<base>/v1/schwab/apps/<app_id>`); for a plain base URL it uses `SCHWAB_TOKEN_SERVICE_APP_ID` (default `default`).

`200` body of both access-token routes:

```json
{
  "access_token": "<opaque>",
  "token_type": "Bearer",
  "expires_at": "2026-12-21T10:30:00Z",
  "refresh_token_expires_at": "2026-12-27T09:00:00Z",
  "app_key": "<schwab app key / client_id>"
}
```

Trade Sensei uses `access_token`, `expires_at` and `refresh_token_expires_at`. It does not need `app_key`, because the Schwab read endpoints take only the bearer token.

Minimum remaining lifetime: every token returned by either access-token route has at least 300 seconds left until `expires_at`. The service refreshes earlier than any client asks, so a client whose renewal margin is below 300 seconds (default 120) never receives the same nearly expired token again.

The forced-refresh request carries the JSON body `{"rejected_expires_at": "<expires_at of the token Schwab rejected>"}`. The route is idempotent: if the service already holds a token with a later `expires_at`, it returns that token without calling Schwab and without counting against the rate limit. Only otherwise does it refresh at Schwab. Several clients of one app that see the same rejected token therefore cause one refresh.

`.../status` body: `{"state": "connected"|"reauth_required"|"not_configured", "expires_at": ..., "refresh_token_expires_at": ..., "last_refresh_at": ...}`.

Errors use Problem Details (`application/problem+json`) with a `code`:

| HTTP | `code` | Meaning for Trade Sensei |
|---|---|---|
| 401 | `INVALID_SERVICE_KEY` | Wrong API key on the account. Not retried. Logged as an error. |
| 403 | `SERVICE_KEY_DISABLED` | Key revoked. Not retried. |
| 403 | `APP_NOT_ALLOWED` | The key is valid but not bound to the requested `app_id`. Not retried. Logged as an error. |
| 503 | `REAUTH_REQUIRED` | The refresh token is expired or revoked, so a human must log in at the token service. |
| 503 | `UPSTREAM_UNAVAILABLE` | Schwab's token endpoint failed. Transient. |
| 429 | `REFRESH_RATE_LIMITED` | Forced refresh called too often. `Retry-After` is read as whole seconds, ignored if not finite, and capped at one hour. |
| 503 | `ENCRYPTION_UNAVAILABLE` | The token service cannot decrypt its stored tokens right now. Transient, handled like `UPSTREAM_UNAVAILABLE`. |
| 422 | `VALIDATION_ERROR` | The token service refused the request itself (for example a malformed `app_id`). Not retried, not a transient failure. Logged as an error. |

Any other 3xx or 4xx answer (for example 404 from a wrong base path) is also not transient: it is reported as a configuration error that asks the user to check the URL.

## Goals / Non-Goals

**Goals:** A remote account holds no long-lived Schwab secret. There is one place to re-authorize. The configuration handling does not change apart from one switch. Local mode keeps working unchanged and needs no token service.

**Non-Goals:** implementing the token service; alerts, metrics or background jobs; cross-service rate-limit coordination; fixing local-mode defects; removing local mode.

## Decisions

### D1 Token source is an account property, not a global setting

The token source is the account property `schwab_token_source` with the values `local` and `remote`. A missing property means `local`. Two more properties belong to remote mode: `schwab_token_service_url` and `schwab_token_service_api_key`.

- **Why:** Trade Sensei is multi-user. One user may use a token service while another runs the local OAuth flow, and one user may have both kinds of account. Account properties are also where every other broker credential lives, so storage, encryption, reading and editing need no new mechanism.
- **Alternative rejected:** an environment setting for the whole instance. It would force every user of the instance onto the same token source.

### D2 Same credential handling as today

The three properties go through the existing paths without special cases:

- Written through `properties` of `AccountCreate` and `AccountUpdate`, encrypted with `encrypt_token`.
- Read back through `GET .../accounts/{account_id}/credentials` for the owning user, like `schwab_app_secret` and `ibkr_flex_token`.
- Edited in `CREDENTIAL_FIELDS` of the account modals. The API key uses the same masked input and show/hide control as the app secret.

The only visible difference between the two modes is the switch and which pair of fields is shown: app key and app secret for `local`, token-service URL and API key for `remote`.

**Property key spelling.** The three keys exist in one spelling only, lowercase. Requests that carry another casing of these keys (for example `SCHWAB_TOKEN_SOURCE`) are rejected with HTTP 422. The existing Schwab keys are read lowercase-first with an uppercase fallback, and a leftover row in the other casing can shadow the current value. One accepted spelling rules that out for the new keys.

- **Alternative considered:** marking the API key write-only (`WRITE_ONLY_PROPERTY_KEYS`, as the SnapTrade consumer key). Rejected for now because the requirement is to treat it exactly like the Schwab app secret, which is readable by its owner.

### D3 URL rule

`schwab_token_service_url` is supplied by a user, and the backend sends requests to it. These rules apply:

1. Scheme: `https`, unless the host ends in `.svc` or `.svc.cluster.local` (cluster-internal), where `http` is also accepted.
2. No credentials, query or fragment in the URL.
3. The token-service client does not follow redirects, uses a short timeout, and only ever calls the three fixed contract paths under `/v1/schwab/apps/{app_id}/`.

The rules are checked when the account is saved (HTTP 422) and again before every token-service request.

- **No host allow-list (decided by the owner):** remote mode must need nothing but the switch, the URL and the API key. An operator-level allow-list would add a deployment step and a second place of configuration.
- **Residual risk, accepted:** a signed-in user can make the backend send a `GET` or `POST` to a host of their choice, limited to the fixed paths above. The response is never returned to the user: it is parsed as a token response and otherwise mapped to a fixed error message. Operators who expose an instance to untrusted users and want to close this can restrict egress at the network level.
- **Alternatives considered:** an operator allow-list (rejected, see above); resolving the host and rejecting private address ranges (does not fit, because the intended deployment is cluster-internal).

### D4 Remote branch in `get_valid_access_token`, no client library spike

`SchwabOAuth.get_valid_access_token(account)` stays the single place that yields an access token. For a remote account it returns the token from the token-service cache (D5) instead of reading and refreshing stored tokens. It reads no `SCHWAB_REFRESH_TOKEN`, no `schwab_app_key` and no `schwab_app_secret` for that account and never calls Schwab's token endpoint.

`SchwabClient` already sends each request with plain httpx and an explicit bearer token. No Schwab client library is involved, so there is nothing that could try to refresh on its own and no spike is needed. `SchwabRemoteSync.fetch` and `SchwabConnection.test` drop their checks for app key, app secret and stored tokens when the account is remote.

The account URL is the complete client URL that the token service shows for copying, `<base>/v1/schwab/apps/<app_id>`, so the app identifier travels with the URL and the account form stays at one switch and two fields. `split_token_service_url` in `token_service.py` splits it into base URL and `app_id`; validation, request URLs and the cache key all use it. A plain base URL is still accepted (legacy); the app identifier then comes from the operator setting `SCHWAB_TOKEN_SERVICE_APP_ID` (default `default`). An `app_id` in the URL wins over the setting. A path that contains `/v1/schwab` but does not end in `/v1/schwab/apps/<app_id>` (for example a copied `/access-token` endpoint) is rejected at save time.

### D5 In-memory cache with single-flight

A module-level cache in `token_service.py` holds `(access_token, expires_at, refresh_token_expires_at)` per cache key. The key is the tuple of token-service base URL, effective `app_id` and a SHA-256 digest of the API key.

- Accounts that point at the same token service with the same key share one token and one fetch. Accounts with a different key never see each other's cached token, even for the same URL.
- A token is reused while more than `SCHWAB_TOKEN_REFRESH_MARGIN_SECONDS` (default 120, must be below 300) remain until `expires_at`.
- Concurrent callers that need a new token share one fetch (`asyncio.Lock` per key, double-checked).
- If a renewal fails with a transient error and the cached token is still before `expires_at`, the cached token is used.
- The token is never written to `account_properties`, to disk or to logs. Each backend process has its own cache; a restart only costs one fetch.
- Changing the URL or the key of an account changes the cache key, so no explicit invalidation is needed.
- After a transient failure without a usable cached token, the failure is remembered for 10 seconds per key. Callers in that window get the same failure without another request, so an outage costs one request instead of one per caller. `REAUTH_REQUIRED` and key rejections are never remembered, so recovery stays automatic (D8).
- After a 429 on a forced refresh, no further forced refresh is sent for that key until the `Retry-After` time has passed (30 seconds if the header is missing, at most one hour).
- A forced refresh first checks the cache: if it already holds a token that expires later than the rejected one, that token is used without a request.
- The cache holds at most 256 entries per table; expired entries are dropped on access and unused locks are released.

### D6 Forced refresh on Schwab 401, at most once per operation

When Schwab answers 401 to a read made with a token from the token service:

1. Call `POST /v1/schwab/apps/{app_id}/access-token/refresh` with `rejected_expires_at` set to the `expires_at` of the rejected token.
2. Replace the cached token with the returned one.
3. Retry the read once.

A second 401 fails the sync or connection test with a `ConfigurationError` (HTTP 400). A sync issues several reads (account numbers, then transaction pages); the forced refresh happens at most once per sync or test, whichever read hits the 401 first. Trade Sensei issues no write calls to Schwab, so repeating a read is always safe.

### D7 Error mapping onto existing exceptions

No new HTTP error shapes are introduced. The sync and test-connection routes already map these exceptions:

| Token-service result | Exception | HTTP at the Trade Sensei API |
|---|---|---|
| 503 `REAUTH_REQUIRED` | `BrokerReauthorizationRequiredError(code="SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED")` | 409 with `code` and message |
| 401 `INVALID_SERVICE_KEY`, 403 `SERVICE_KEY_DISABLED`, 403 `APP_NOT_ALLOWED` | `ConfigurationError` naming the cause | 400 |
| 503 `UPSTREAM_UNAVAILABLE`, 503 `ENCRYPTION_UNAVAILABLE`, 429 `REFRESH_RATE_LIMITED`, timeout, connection error, other 5xx (and no usable cached token) | `UpstreamServiceUnavailableError` | 503 (with `Retry-After` for 429) |
| 422 `VALIDATION_ERROR`, any other unexpected 3xx/4xx answer | `ConfigurationError` asking to check the URL and app identifier | 400 |
| Missing URL or API key, URL not allowed | `ConfigurationError` | 400 |

The `REAUTH_REQUIRED` message tells the user to re-authorize at the token service. It does not point to the local Connect button.

### D8 No paused state, no probe, no alert

Every Schwab access in Trade Sensei is started by a user action. There is no paused state today and none is added. After `REAUTH_REQUIRED` nothing is remembered: the next sync or test asks the token service again and succeeds once it is connected. Trade Sensei sends no notification and exports no metric for remote mode. The token service is the only alert source.

### D9 Local OAuth actions are refused for remote accounts

For an account with `schwab_token_source = remote`:

- `POST /api/v1/broker/schwab/authorize/{account_id}`, `POST /api/v1/broker/schwab/complete/{account_id}` and `DELETE /api/v1/broker/schwab/connect/{account_id}` answer HTTP 409 with `detail = {"code": "SCHWAB_TOKEN_SOURCE_REMOTE", "message": ...}`.
- `GET /api/v1/broker/schwab/callback` is unauthenticated and resolves the account from `state`. If that account is remote, it exchanges no code, stores nothing and answers 409 with the existing HTML failure page.

Switching the token source deletes nothing. `schwab_app_key`, `schwab_app_secret` and the stored OAuth tokens stay in `account_properties` and are not read in remote mode. Switching back to `local` therefore works without a new login while the local refresh token is still valid.

**Warning (documented in the UI hint and the user guide):** a local login for a Schwab app that a token service also manages revokes the token service's refresh token and breaks every other client of that app. Use `local` only for an app that no token service manages, or log in at the token service again afterwards.

### D10 Status shows the token source and the real remaining lifetime

`GET /api/v1/broker/schwab/status/{account_id}` (`BrokerStatusResponse`) gains:

- `token_source`: `local` or `remote`, for every Schwab account.
- `token_service_state`: `connected`, `reauth_required`, `not_configured`, `rejected` or `unreachable`. `null` in local mode.
- `refresh_token_expires_at` and `days_remaining` (whole days, rounded down, never negative). `null` in local mode and when the token service gave no value.

In remote mode the handler calls `GET /v1/schwab/apps/{app_id}/status` once per request. `connected` is `true` only for the state `connected`. `rejected` covers `INVALID_SERVICE_KEY`, `SERVICE_KEY_DISABLED` and `APP_NOT_ALLOWED`; `unreachable` covers timeouts, connection errors and other failures. The status endpoint itself always answers 200 for an existing account. Local-mode fields and their meaning do not change.

### D11 Secrets and transport

- The API key and the access token are never logged. The token-service client redacts the `Authorization` header in exception text.
- The client uses a timeout of `SCHWAB_TOKEN_SERVICE_TIMEOUT_SECONDS` (default 5) and does not follow redirects.
- The existing MCP interface exposes neither account credentials nor tokens; this does not change.

## Risks / Trade-offs

- **The token service becomes a dependency for remote accounts.** Mitigation: a cached token bridges short outages, the failure is a clear 503, and local mode remains available.
- **The owner can read the API key back**, like the Schwab app secret today. Accepted for consistency (D2). The key only yields short-lived access tokens for the apps it is bound to and can be revoked at the token service.
- **Shared rate limits.** Other services of the same operator that read tokens for the same Schwab app share its request budget. Trade Sensei's request volume is low; this is accepted.
- **Stale local tokens after a long time in remote mode.** Switching back to `local` after more than 7 days needs a new local login. That is the normal local behaviour.

## Migration Plan

1. Deploy the token service and log in once there. Create an API key for Trade Sensei, bound to the app.
2. Deploy Trade Sensei with this change. Existing accounts have no `schwab_token_source` and stay `local`.
3. In the account's edit dialog switch the token source to `remote`, enter the URL and the API key, save, run Test Connection and one sync.
4. Rollback: switch the account back to `local`. Re-authorize locally if the stored local tokens have expired. Mind the warning in D9.

No database migration and no data backfill are needed.

## Open Questions

- **Write-only API key.** If the key should not be readable after saving, adding it to `WRITE_ONLY_PROPERTY_KEYS` is a small follow-up. It would differ from how the Schwab app secret is handled.
