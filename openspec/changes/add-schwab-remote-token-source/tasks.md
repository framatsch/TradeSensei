<!-- No client-library spike: `SchwabClient` calls Schwab with plain httpx and an explicit bearer token (design.md D4). -->

## 1. Configuration and constants

- [x] 1.1 Add `schwab_token_service_app_id` (default `default`), `schwab_token_service_timeout_seconds` (5) and `schwab_token_refresh_margin_seconds` (120, validator rejects 300 or more) to `Settings` in `backend/app/core/config.py`
- [x] 1.2 Add the property keys `SCHWAB_TOKEN_SOURCE_KEY = "schwab_token_source"`, `SCHWAB_TOKEN_SERVICE_URL_KEY = "schwab_token_service_url"`, `SCHWAB_TOKEN_SERVICE_API_KEY_KEY = "schwab_token_service_api_key"` and the codes `SCHWAB_TOKEN_SOURCE_REMOTE`, `SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED` to `backend/app/core/constants.py`
- [x] 1.3 Add `SchwabTokenSourceRemoteError(ConfigurationError)` with a `code` attribute to `backend/app/core/exceptions.py`

## 2. Token service client

- [x] 2.1 Create `backend/app/services/brokers/schwab/token_service.py` with `validate_token_service_url(url)` (scheme rule, no userinfo/query/fragment; design.md D3)
- [x] 2.2 In the same module add `SchwabTokenServiceClient` with `fetch_access_token()`, `force_refresh(rejected_expires_at)` and `status()` (httpx, timeout, `follow_redirects=False`, Problem Details parsing into typed errors for `INVALID_SERVICE_KEY`, `SERVICE_KEY_DISABLED`, `APP_NOT_ALLOWED`, `REAUTH_REQUIRED`, `UPSTREAM_UNAVAILABLE`, `REFRESH_RATE_LIMITED` and a generic unavailable error)
- [x] 2.3 Add the module-level token cache keyed by (URL, app id, SHA-256 of the API key) with a per-key `asyncio.Lock`, the renewal margin, reuse of a still-valid token on transient errors, and removal of the entry on key or app rejection (design.md D5)
- [x] 2.4 Redact the `Authorization` header and token values from exception text and logs
- [x] 2.5 Unit tests with mocked httpx transport for every row of the contract error table, the redirect case, URL validation (https, `.svc` http, external http, credentials, query, fragment; no host allow-list, design.md D3), ten concurrent callers ⇒ one fetch, reuse while valid, renewal inside the margin, transient error with valid cache, separate cache entries for different API keys

## 3. Account properties

- [x] 3.1 Extend `_validate_properties` of `AccountCreate` and `AccountUpdate` in `backend/app/schemas/account.py`: value check for `schwab_token_source`, URL check through `validate_token_service_url`, rejection of other casings of the three keys, rejection on non-Schwab account types
- [x] 3.2 In `AccountService` create and update (`backend/app/services/account_service.py`): when the resulting token source is `remote`, require URL and API key from the request or the stored properties and re-validate a stored URL
- [x] 3.3 Confirm that `get_account_credentials` returns the three properties without any change (they are neither in `WRITE_ONLY_PROPERTY_KEYS` nor in `HIDDEN_CREDENTIAL_PROPERTY_KEYS`) and cover it with a test, including the 404 for another user's account
- [x] 3.4 API tests in `backend/tests/test_accounts_api.py` for 422 on invalid value, plain-http external URL, URL with credentials or query, other casing, missing URL or key, non-Schwab type

## 4. Schwab OAuth and adapter

- [x] 4.1 Add a helper `token_source_of(account, provided=None)` in `backend/app/services/brokers/schwab/oauth.py` (missing property ⇒ `local`)
- [x] 4.2 Branch `SchwabOAuth.get_valid_access_token` on the token source: remote returns the cached or fetched token-service token and touches no stored token property, app key or app secret
- [x] 4.3 Raise `SchwabTokenSourceRemoteError` in `start_authorization`, `complete_connection`, `complete_callback` and `disconnect` for remote accounts, before any property is written or deleted
- [x] 4.4 In `backend/app/services/brokers/schwab/adapter.py`: skip the app-key, app-secret and stored-token checks in `SchwabRemoteSync.fetch` and `SchwabConnection.test` for remote accounts; let `SchwabConnection.test` resolve the three properties from the request first, then from the account
- [x] 4.5 Wrap the `SchwabClient` reads of both paths for remote accounts: on `httpx.HTTPStatusError` with status 401 call `force_refresh` with the rejected token's `expires_at`, retry the read once, and raise `ConfigurationError` on a second 401; at most one forced refresh per sync or test (design.md D6)
- [x] 4.6 Map token-service errors to `BrokerReauthorizationRequiredError`, `ConfigurationError` and `UpstreamServiceUnavailableError` as in design.md D7
- [x] 4.7 Extend `SchwabOAuth.get_status` and `BrokerStatusResponse` (`backend/app/schemas/broker.py`) with `token_source`, `token_service_state`, `refresh_token_expires_at` and `days_remaining` (design.md D10)
- [x] 4.8 Unit tests in `backend/tests/test_broker_service.py`: local unchanged and no token-service call; remote sync without app credentials; nothing written to `account_properties` in remote mode; 401 ⇒ forced refresh with `rejected_expires_at` ⇒ retry success; second 401 ⇒ error; 429 on forced refresh; `REAUTH_REQUIRED` ⇒ 409 code, then success on the next attempt; each rejected-key code ⇒ 400; transient failure with and without a cached token; switch back to local uses stored tokens; status for local, connected, reauth required, rejected and unreachable

## 5. API routes

- [x] 5.1 Map `SchwabTokenSourceRemoteError` to HTTP 409 with `detail = {"code", "message"}` in `start_schwab_authorization`, `complete_schwab_connection` and `disconnect_schwab` in `backend/app/api/v1/broker.py`, and document the 409 in the route `responses`
- [x] 5.2 Return HTTP 409 with the HTML failure page from `schwab_callback` when the resolved account is remote
- [x] 5.3 Document the 409 `SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED` response on `POST /broker/sync/{account_id}` and on the test-connection route in `backend/app/api/v1/accounts.py`
- [x] 5.4 API tests for the four guarded routes (409 for the owner, 404 for another user) and for both status variants
- [x] 5.5 Regenerate `backend/openapi.json` and the frontend client in `frontend/lib/api/`

## 6. Frontend

- [ ] 6.1 `frontend/components/settings/modals/BrokerAccountEditModal.tsx`: add the token-source switch for Schwab accounts; show `schwab_app_key`/`schwab_app_secret` for `local` and `schwab_token_service_url`/`schwab_token_service_api_key` for `remote`, using the existing `CREDENTIAL_FIELDS` inputs and show/hide control; always send `schwab_token_source` with the save and with Test Connection
- [ ] 6.2 `frontend/components/settings/modals/BrokerAccountCreateModal.tsx`: the same switch and fields on create
- [ ] 6.3 Add the hint text next to the switch: a local login for a Schwab app that a token service also manages revokes the token service's refresh token
- [ ] 6.4 `frontend/components/settings/modals/SchwabConnectSection.tsx`: for `token_source` `remote` show the token source, the token-service state and the remaining days, and hide the Connect, paste-URL and Disconnect controls
- [ ] 6.5 Show the message of a 409 `SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED` in `frontend/components/imports/ImportForm.tsx` and in the Test Connection result, without the SnapTrade reconnect action
- [ ] 6.6 Jest tests: field switching in both modals, save payload for both modes, remote status panel, hidden controls, re-authorization message

## 7. Documentation and verification

- [ ] 7.1 `docs/dev-guide.md`: the three new settings and the URL rule
- [ ] 7.2 `docs/user-guide.md`: choosing the token source, where the API key comes from, the re-authorization message, the warning about local logins, and switching back to `local`
- [ ] 7.3 Run `openspec validate add-schwab-remote-token-source --strict`, the backend tests, lint and type checks, and the frontend tests
