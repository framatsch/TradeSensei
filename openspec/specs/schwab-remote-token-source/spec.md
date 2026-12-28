# schwab-remote-token-source Specification

## Purpose
Lets a Schwab account get its access tokens from an external token service instead of the local OAuth flow.

## Requirements
### Requirement: Per-account Schwab token source
Each Schwab broker account SHALL have a token source, stored as the account property `schwab_token_source` with the value `local` or `remote`. A missing property SHALL mean `local`. `local` SHALL be the existing OAuth flow with tokens stored on the account, and SHALL remain a complete, permanently supported mode that needs no token service. `remote` SHALL obtain access tokens from an external Schwab token service. The token source SHALL apply to one account only; other accounts of the same or another user SHALL NOT be affected. The requirements of the `schwab-oauth-connect` capability SHALL keep applying unchanged to accounts whose token source is `local`.

#### Scenario: Default stays local
- **WHEN** a Schwab account has no `schwab_token_source` property
- **THEN** the system SHALL treat the account as `local` and behave exactly as before this change

#### Scenario: Operation without a token service
- **WHEN** no account of the instance uses `remote` and no token-service setting is configured
- **THEN** Schwab connect, sync and test connection SHALL work completely and the system SHALL make no request to any token service

#### Scenario: Two accounts with different token sources
- **WHEN** one Schwab account has `schwab_token_source` `remote` and another has `local`
- **THEN** a sync of the first SHALL use the token service and a sync of the second SHALL use its locally stored tokens

#### Scenario: Invalid value rejected
- **WHEN** an account is created or updated with `schwab_token_source` set to a value other than `local` or `remote`
- **THEN** the system SHALL reject the request with HTTP 422

#### Scenario: Token source on a non-Schwab account
- **WHEN** an account whose type is not `schwab` is created or updated with `schwab_token_source`, `schwab_token_service_url` or `schwab_token_service_api_key`
- **THEN** the system SHALL reject the request with HTTP 422

### Requirement: Token service properties use the existing credential handling
In remote mode the account SHALL hold the token-service client URL (`<base>/v1/schwab/apps/<app_id>`, or the plain base URL) in the property `schwab_token_service_url` and the token-service API key in the property `schwab_token_service_api_key`. Both, and `schwab_token_source`, SHALL be handled like the existing account credentials: supplied through `properties` of the account create and update requests, stored Fernet-encrypted in `account_properties`, returned to the owning user by the account credentials endpoint, and edited in the account dialogs with the same masked input and show/hide control as the Schwab app secret. An empty value for `schwab_token_service_url` or `schwab_token_service_api_key` SHALL be accepted as long as the token source is not `remote`. The three keys SHALL be accepted in this lowercase spelling only; a request carrying another casing of these keys SHALL be rejected with HTTP 422. The API key SHALL NOT be written to logs and SHALL NOT be exposed through the MCP interface. Saving an account with `schwab_token_source` `remote` SHALL require that the URL and the API key are present after the update is applied.

#### Scenario: Switching an account to remote
- **WHEN** the owner updates a Schwab account with `schwab_token_source` `remote`, a valid `schwab_token_service_url` and a `schwab_token_service_api_key`
- **THEN** the three values SHALL be stored encrypted on the account
- **THEN** the next sync or connection test of that account SHALL obtain its access token from the token service

#### Scenario: Stored values are read back like other credentials
- **WHEN** the owner requests the credentials of a remote Schwab account
- **THEN** the response SHALL contain `schwab_token_source`, `schwab_token_service_url` and `schwab_token_service_api_key` in the same way it contains `schwab_app_key` and `schwab_app_secret`

#### Scenario: Credentials of another user's account
- **WHEN** a user requests the credentials of a Schwab account owned by a different user
- **THEN** the system SHALL respond with HTTP 404 and SHALL NOT reveal the token-service URL or API key

#### Scenario: Remote selected without URL or key
- **WHEN** an account is saved with `schwab_token_source` `remote` and no `schwab_token_service_url` or no `schwab_token_service_api_key` is supplied or stored
- **THEN** the system SHALL reject the request with a validation error naming the missing property

#### Scenario: Other casing rejected
- **WHEN** an account update carries the property key `SCHWAB_TOKEN_SERVICE_URL`
- **THEN** the system SHALL reject the request with HTTP 422 and SHALL NOT store a second row for the same logical property

#### Scenario: Form shows one pair of fields
- **WHEN** the user selects `remote` in the Schwab account dialog
- **THEN** the dialog SHALL show the token-service URL and API key fields instead of the app key and app secret fields
- **THEN** selecting `local` SHALL show the app key and app secret fields instead

### Requirement: Token service URL safeguard
The system SHALL accept a `schwab_token_service_url` only if it uses the scheme `https`, or the scheme `http` with a host ending in `.svc` or `.svc.cluster.local`, and only if it contains no user information, query or fragment and its host consists only of valid host name or IP address characters (no whitespace, control characters, backslashes or percent escapes). Its path SHALL either end in `/v1/schwab/apps/<app_id>` (optional trailing slash, `app_id` matching `^[a-z0-9][a-z0-9-]{0,62}$`) or contain no `/v1/schwab` at all; any other path containing `/v1/schwab` SHALL be rejected. An `app_id` in the URL SHALL take precedence over the setting `SCHWAB_TOKEN_SERVICE_APP_ID`, which applies only to a plain base URL. Requests SHALL go to `<base>/v1/schwab/apps/<app_id>/...` without repeating the app path. The rule SHALL be checked when the account is saved and again before every request to the token service. The token-service client SHALL NOT follow HTTP redirects and SHALL call only the token-service paths under `/v1/schwab/apps/{app_id}/`. The body of a token-service response SHALL NOT be returned to the user; failures SHALL be reported with fixed messages. Remote mode SHALL need no operator setting beyond the account's own properties.

#### Scenario: HTTPS host accepted
- **WHEN** an account is saved with `schwab_token_service_url` `https://tokens.example.com`
- **THEN** the system SHALL accept the URL

#### Scenario: Plain HTTP to an external host
- **WHEN** an account is saved with `schwab_token_service_url` `http://tokens.example.com`
- **THEN** the system SHALL reject the request with HTTP 422

#### Scenario: Cluster-internal HTTP allowed
- **WHEN** an account is saved with `schwab_token_service_url` `http://token-service.example.svc.cluster.local:8000`
- **THEN** the system SHALL accept the URL

#### Scenario: URL with credentials or query
- **WHEN** an account is saved with `schwab_token_service_url` `https://user:secret@tokens.example.com/?x=1`
- **THEN** the system SHALL reject the request with HTTP 422

#### Scenario: Remote mode without operator configuration
- **WHEN** no token-service setting is configured on the instance and a user saves a Schwab account with `schwab_token_source` `remote`, a valid URL and an API key
- **THEN** the system SHALL accept the account

#### Scenario: Redirect from the token service
- **WHEN** the token service answers a request with an HTTP redirect
- **THEN** the client SHALL NOT follow it and SHALL treat the response as a token-service failure

#### Scenario: Response body is not echoed
- **WHEN** the configured host answers with an unexpected body
- **THEN** the operation SHALL fail with a fixed token-service error message and SHALL NOT include that body in the response

### Requirement: Access token retrieval from the token service
For an account in remote mode the system SHALL obtain the Schwab access token with `GET {schwab_token_service_url}/v1/schwab/apps/{app_id}/access-token` and the header `Authorization: Bearer <schwab_token_service_api_key>`, where `{app_id}` is the operator setting `SCHWAB_TOKEN_SERVICE_APP_ID` (default `default`). It SHALL use `access_token`, `expires_at` and `refresh_token_expires_at` from the response. It SHALL keep the token only in process memory. It SHALL NOT call Schwab's token endpoint for that account, and it SHALL NOT read or require `schwab_app_key`, `schwab_app_secret` or a stored refresh token for that account. Cached tokens SHALL be keyed by token-service URL, `app_id` and a digest of the API key, so that a token is never served to an account configured with a different API key. `SCHWAB_TOKEN_REFRESH_MARGIN_SECONDS` SHALL be lower than 300, the minimum remaining lifetime the token service guarantees for every token it returns.

#### Scenario: First sync in remote mode
- **WHEN** a sync is requested for a remote account and no token is cached
- **THEN** the system SHALL fetch a token from the token service and call Schwab with it as the Bearer credential

#### Scenario: Remote account without app credentials
- **WHEN** a remote account has no `schwab_app_key`, no `schwab_app_secret` and no stored OAuth tokens
- **THEN** sync and test connection SHALL still work

#### Scenario: Concurrent requests share one fetch
- **WHEN** ten operations for the same token service, app and API key start at the same time with no cached token
- **THEN** the system SHALL call the token service exactly once

#### Scenario: Token reused while valid
- **WHEN** a cached token's `expires_at` is more than `SCHWAB_TOKEN_REFRESH_MARGIN_SECONDS` (default 120) in the future
- **THEN** the system SHALL reuse the cached token without calling the token service

#### Scenario: Token renewed before expiry
- **WHEN** less than `SCHWAB_TOKEN_REFRESH_MARGIN_SECONDS` remain until the cached token's `expires_at`
- **THEN** the system SHALL fetch a new token before the next Schwab request

#### Scenario: Different API key does not share the cache
- **WHEN** two accounts use the same token-service URL with different API keys
- **THEN** a token cached for one SHALL NOT be used for the other

#### Scenario: Renewal margin must stay below the guaranteed lifetime
- **WHEN** `SCHWAB_TOKEN_REFRESH_MARGIN_SECONDS` is set to 300 or more
- **THEN** the configuration SHALL be rejected with a validation error at startup

#### Scenario: Nothing persisted in remote mode
- **WHEN** a remote account is synced or tested
- **THEN** the system SHALL NOT write `SCHWAB_ACCESS_TOKEN`, `SCHWAB_REFRESH_TOKEN` or `SCHWAB_TOKEN_EXPIRES_AT` for that account and SHALL NOT write the fetched token to disk or logs

### Requirement: Forced refresh after Schwab rejects a token
When Schwab answers HTTP 401 to a read request made with a token from the token service, the system SHALL call `POST {schwab_token_service_url}/v1/schwab/apps/{app_id}/access-token/refresh` with the JSON body `{"rejected_expires_at": <expires_at of the rejected token>}` once, replace the cached token with the returned one, and retry the read once. This SHALL happen at most once per sync or connection test. A second 401 SHALL fail the operation with an error and SHALL NOT be retried.

#### Scenario: Revoked access token recovered
- **WHEN** Schwab returns 401 during a sync of a remote account and the forced refresh returns a new token
- **THEN** the retried read SHALL succeed and the sync SHALL complete

#### Scenario: Forced refresh names the rejected token
- **WHEN** Schwab returns 401 for a token whose `expires_at` is `2026-12-21T10:30:00Z`
- **THEN** the forced-refresh request body SHALL contain `rejected_expires_at` `2026-12-21T10:30:00Z`
- **THEN** the system SHALL use the returned token whether or not the token service contacted Schwab

#### Scenario: Still unauthorized after forced refresh
- **WHEN** Schwab returns 401 again after the forced refresh
- **THEN** the operation SHALL fail with HTTP 400 and the system SHALL NOT retry further

#### Scenario: Forced refresh rate-limited
- **WHEN** the token service answers the forced refresh with 429 `REFRESH_RATE_LIMITED`
- **THEN** the operation SHALL fail with HTTP 503 without retrying the Schwab request

#### Scenario: Local account is not affected
- **WHEN** Schwab returns 401 for an account whose token source is `local`
- **THEN** the system SHALL NOT call any token service

### Requirement: Re-authorization required at the token service
When the token service answers with 503 and `code` `REAUTH_REQUIRED`, the sync or connection test SHALL fail with HTTP 409, the code `SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED` and a message telling the user to re-authorize at the token service. The system SHALL NOT keep a paused state and SHALL NOT run a background probe: every later attempt SHALL ask the token service again. In remote mode the system SHALL NOT send any alert or notification about token expiry and SHALL NOT export a token-expiry metric; warning about expiry is the token service's responsibility.

#### Scenario: Refresh token expired at the token service
- **WHEN** a sync is requested for a remote account and the token service returns 503 `REAUTH_REQUIRED`
- **THEN** the response SHALL be HTTP 409 with `code` `SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED`
- **THEN** the message SHALL name the token service as the place to re-authorize and SHALL NOT ask the user to use the local Connect action

#### Scenario: Automatic recovery after re-login
- **WHEN** the token service has been re-authorized after a `REAUTH_REQUIRED` failure and the user starts the sync again
- **THEN** the sync SHALL fetch a new token and complete without any other action in Trade Sensei

#### Scenario: No alert in remote mode
- **WHEN** the token service reports `REAUTH_REQUIRED` or a refresh token close to expiry
- **THEN** the system SHALL NOT send an email, webhook or other notification

### Requirement: Token service failures
Connection errors, timeouts (`SCHWAB_TOKEN_SERVICE_TIMEOUT_SECONDS`, default 5), HTTP 5xx other than `REAUTH_REQUIRED`, and 503 `UPSTREAM_UNAVAILABLE` SHALL be treated as transient. If a cached token is still before its `expires_at`, the system SHALL keep using it. Otherwise the operation SHALL fail with HTTP 503. HTTP 401 `INVALID_SERVICE_KEY`, 403 `SERVICE_KEY_DISABLED` and 403 `APP_NOT_ALLOWED` SHALL fail the operation with HTTP 400 without retry, SHALL be logged at error level, and SHALL discard any cached token for that key. Error messages and logs SHALL NOT contain the API key or a token value.

#### Scenario: Token service briefly down with valid cached token
- **WHEN** a renewal attempt times out and the cached token is 10 minutes from `expires_at`
- **THEN** the sync SHALL proceed with the cached token

#### Scenario: Token service down and no usable token
- **WHEN** the token service is unreachable and no unexpired token is cached
- **THEN** the sync SHALL fail with HTTP 503 and a message naming the token service

#### Scenario: Schwab token endpoint down behind the token service
- **WHEN** the token service answers 503 `UPSTREAM_UNAVAILABLE` and no unexpired token is cached
- **THEN** the sync SHALL fail with HTTP 503

#### Scenario: Wrong API key
- **WHEN** the token service answers 401 `INVALID_SERVICE_KEY`
- **THEN** the operation SHALL fail with HTTP 400 and a message saying the token-service API key was rejected, without retry

#### Scenario: Key disabled
- **WHEN** the token service answers 403 `SERVICE_KEY_DISABLED`
- **THEN** the operation SHALL fail with HTTP 400 and a message saying the token-service API key is disabled, without retry

#### Scenario: Key not bound to the requested app
- **WHEN** the token service answers 403 `APP_NOT_ALLOWED`
- **THEN** the operation SHALL fail with HTTP 400 and a message naming the app identifier, without retry

### Requirement: Test connection in remote mode
For remote mode the Schwab connection test SHALL fetch an access token from the token service and call the Schwab account-numbers endpoint with it. It SHALL use the token-source properties supplied in the request and fall back to the properties stored on the account, like the other broker connection tests. A stored API key SHALL only be combined with the stored URL: if the request carries a URL that differs from the stored one, it SHALL also carry the API key. It SHALL NOT require stored OAuth tokens, an app key or an app secret. The forced-refresh rule and the error mapping of this capability SHALL apply.

#### Scenario: Test with stored remote properties
- **WHEN** a connection test is requested for a saved remote account without properties in the request
- **THEN** the system SHALL use the stored URL and API key, fetch a token and report success when Schwab returns account data

#### Scenario: Test with values not yet saved
- **WHEN** a connection test request carries `schwab_token_source` `remote`, a URL and an API key
- **THEN** the system SHALL test with the supplied values and SHALL NOT store them

#### Scenario: Supplied URL is not allowed
- **WHEN** a connection test request carries a `schwab_token_service_url` that violates the URL safeguard
- **THEN** the test SHALL fail with HTTP 400 without sending a request to that host

### Requirement: Local OAuth actions refused for remote accounts
For an account whose token source is `remote`, `POST /api/v1/broker/schwab/authorize/{account_id}`, `POST /api/v1/broker/schwab/complete/{account_id}` and `DELETE /api/v1/broker/schwab/connect/{account_id}` SHALL respond with HTTP 409 and a `detail` object whose `code` is `SCHWAB_TOKEN_SOURCE_REMOTE`. `GET /api/v1/broker/schwab/callback` SHALL NOT exchange the code and SHALL respond with HTTP 409 when the `state` resolves to a remote account. Switching the token source in either direction SHALL NOT delete `schwab_app_key`, `schwab_app_secret`, the stored OAuth token properties or the token-service properties. The account dialog SHALL warn that a local login for a Schwab app that a token service also manages revokes the token service's refresh token.

#### Scenario: Authorization started for a remote account
- **WHEN** the owner calls `POST /api/v1/broker/schwab/authorize/{account_id}` for a remote account
- **THEN** the response SHALL be HTTP 409 with `code` `SCHWAB_TOKEN_SOURCE_REMOTE` and no PKCE or state record SHALL be stored

#### Scenario: Disconnect for a remote account
- **WHEN** the owner calls `DELETE /api/v1/broker/schwab/connect/{account_id}` for a remote account
- **THEN** the response SHALL be HTTP 409 with `code` `SCHWAB_TOKEN_SOURCE_REMOTE` and no stored property SHALL be deleted

#### Scenario: Callback arrives after the account was switched to remote
- **WHEN** the callback receives a `state` that resolves to an account whose token source is now `remote`
- **THEN** the system SHALL NOT exchange the code, SHALL NOT store tokens and SHALL respond with HTTP 409

#### Scenario: Remote account of another user
- **WHEN** a user calls one of the guarded endpoints for a remote account owned by a different user
- **THEN** the response SHALL be HTTP 404, as for local accounts

#### Scenario: Switching back to local
- **WHEN** an account is switched from `remote` to `local` and still has valid stored OAuth tokens and app credentials
- **THEN** the next sync SHALL use the locally stored tokens without a new OAuth login

#### Scenario: Controls hidden in remote mode
- **WHEN** the Schwab connection section is shown for a remote account
- **THEN** the Connect, paste-URL and Disconnect controls SHALL NOT be shown

### Requirement: Schwab connection status reports the token source
`GET /api/v1/broker/schwab/status/{account_id}` SHALL include `token_source` (`local` or `remote`). In remote mode it SHALL query `GET {schwab_token_service_url}/v1/schwab/apps/{app_id}/status` and report `token_service_state` as `connected`, `reauth_required`, `not_configured`, `rejected` (the token service refused the API key or the app) or `unreachable`. It SHALL report `refresh_token_expires_at` and `days_remaining`, computed as whole days until `refresh_token_expires_at`, rounded down and never negative. `connected` SHALL be `true` only when the state is `connected`. In local mode `token_service_state`, `refresh_token_expires_at` and `days_remaining` SHALL be `null` and `connected` SHALL keep its existing meaning. The response SHALL NOT include token values, the API key or the token-service URL. The endpoint SHALL answer HTTP 200 for an existing owned account whatever the token service returns.

#### Scenario: Local account
- **WHEN** the status of a local Schwab account is requested
- **THEN** `token_source` SHALL be `local`, `token_service_state` SHALL be `null` and no token service SHALL be called

#### Scenario: Remote and connected
- **WHEN** the token service reports `connected` with `refresh_token_expires_at` 3 days and 5 hours ahead
- **THEN** `token_source` SHALL be `remote`, `connected` SHALL be `true`, `token_service_state` SHALL be `connected` and `days_remaining` SHALL be `3`

#### Scenario: Remote and re-authorization required
- **WHEN** the token service reports `reauth_required`
- **THEN** `connected` SHALL be `false` and `token_service_state` SHALL be `reauth_required`

#### Scenario: Token service unreachable
- **WHEN** the status request to the token service times out
- **THEN** the response SHALL be HTTP 200 with `connected` `false` and `token_service_state` `unreachable`

#### Scenario: API key rejected
- **WHEN** the token service answers the status request with 401 `INVALID_SERVICE_KEY`
- **THEN** the response SHALL be HTTP 200 with `connected` `false` and `token_service_state` `rejected`

#### Scenario: Status shown in the account dialog
- **WHEN** the Schwab connection section is shown for a remote account whose `days_remaining` is `3`
- **THEN** it SHALL show the token source, the token-service state and the remaining days

