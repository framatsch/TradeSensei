# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security
- [frontend] The vulnerable `glob` and `minimatch` copies required by jest 30 (development only) are raised to patched versions with `overrides` in `package.json`.

## [1.31.0] - 2027-01-01

### Added
- [backend] Option spreads have a net price (`combo-net-price`): the trade endpoints and the MCP tool `get_trade` return `combo_units`, `net_entry_price` and `net_exit_price` per spread. A positive price is a credit, a negative one a debit. Combos that contain anything but options keep empty values.
- [frontend] The trade list, the trade card and the execution summary show the number of spreads and the net entry and exit price of option spreads, marked `Cr` or `Db`.

### Changed
- [frontend] The trade list columns `Entry Price` and `Exit Price` are titled `Entry` and `Exit`.

### Fixed
- [backend] Overview and reporting no longer fail with "Include Open" when the portfolio has open trades. Their figures count closed trades only, so open trades do not lower the win rate either.

### Security
- [frontend] Vulnerable transitive packages (`cross-spawn`, `js-yaml`, `semver`, `postcss-selector-parser`, `ws`) are raised to patched versions. Where a parent package pins an old version, `overrides` in `package.json` lift it.

## [1.30.0] - 2026-12-30

### Changed
- [backend] The MCP tool `edit_trade_leg` no longer accepts `pnl`: the P&L of every trade is computed from its prices. `close_trade` now also accepts closing trades without a broker P&L, such as an expiry or an exercise.

### Fixed
- [backend] Spreads whose legs are closed with separate orders, by expiry, or by exercise are closed by the import (`close-combo-legs-individually`). Before, the spread stayed open and each close became a false trade with an entry price of 0.001. Undocumented false trades disappear with the next import that brings a new execution; documented ones stay and can be moved with `close_trade`.
- [backend] The P&L of a spread is computed from its prices for every broker. Before, the commission of closed IBKR spreads was subtracted twice. A migration corrects the stored results of closed spreads, including documented ones, so the net P&L of these trades changes.
- [backend] Commission credits from IBKR raise the net P&L instead of lowering it.
- [backend] An open spread stays open after a leg is split, moved, detached, deleted, or restored, and after a corporate action. A split or merged leg keeps strike, expiry, and option type.
- [frontend] The totals row of the execution summary shows the P&L of the trade, and commission credits are shown as negative amounts.

## [1.29.2] - 2026-12-28

### Fixed
- [frontend] Trade form, Advanced Mode: quantity, average entry price, commission and open/close dates are recalculated while you type leg values. Before, they could stay at the values of the empty leg.
- [backend] Changes are saved before the API answers. Before, the commit ran after the response, so a request sent right afterwards could miss the new data: a new metric or tag was missing from its list, or the login right after registration failed.

## [1.29.1] - 2026-12-26

### Added
- [frontend] A new token comes with a ready configuration for Claude Desktop, the Claude connector, and Claude Code. "How do I connect a client?" in the settings shows the same with a placeholder.

### Changed
- [frontend] The dialog to generate and edit tokens is wider and shows permissions and accounts side by side, so that it needs no scrolling on a computer.

### Fixed
- [docs] The instructions for Claude Desktop named a package that does not exist.

## [1.29.0] - 2026-12-26

### Added
- [backend] MCP tokens have permissions and can be limited to single accounts (`add-mcp-token-permissions`). A token lists and runs only the tools it may use, and everything outside its accounts is "not found". New tokens are read only unless stated otherwise. `PATCH /settings/tokens/{id}` changes name, permissions, and accounts of an active token without a new token value.
- [backend] MCP tool `import_from_broker` starts the import of one account and never runs beside another one. `list_accounts` shows whether an account can be imported and how the last import ended, only for tokens that may import.
- [backend] MCP tool `get_performance_report` returns key figures and P&L per month, symbol, and asset class, after commission and without single trades.
- [frontend] One dialog to generate and edit tokens, with presets, single permissions, and accounts. The token list shows both.

### Changed
- [backend] Existing tokens keep their tools and see all accounts. `get_trade_legs` only reads and is now available to them as well. "Allow changing trades" became the permission "Change trades" and can be changed later.
- [backend] The MCP tool `update_taxonomy` no longer says how many trades or check-ins use a tag when it refuses to remove a scope.
- [backend] A token that is created or edited by this version is refused by 1.28.1 and older, because these do not know the limits. While the update is rolled out, creating a token can fail for a short time. After a return to 1.28.1, tokens can be created again only after `alembic downgrade b7c4e19d2f60`, which revokes the tokens created or edited in the meantime.

### Removed
- [backend] `can_edit_trades` in the token API, replaced by `scopes`.

### Security
- [backend] A legacy MCP stream (`/mcp/sse`) belongs to the token that opened it. Before, another token of the same user could post to it or take it over by its session id.

## [1.28.1] - 2026-12-24

### Changed
- [backend] The tools that change trades (`get_trade_legs`, `close_trade`, `edit_trade_leg`) are now part of the normal MCP connection `/mcp`, so that no second connection is needed. They are listed only for tokens with "Allow changing trades" and marked as reading or changing data, so that a client can ask for approval per tool.

### Removed
- [backend] The separate MCP endpoint `POST /mcp/trade-editing` from 1.28.0.

## [1.28.0] - 2026-12-24

### Added
- [backend] Separate MCP endpoint `POST /mcp/trade-editing` that lets an agent change trades (`add-mcp-trade-editing`): `get_trade_legs`, `close_trade`, and `edit_trade_leg`. `close_trade` closes a spread whose short leg was bought back while the worthless long leg stays open at the broker. Every change is previewed first, is stored only with the returned confirmation code, and is protected from later imports.
- [backend] Personal access tokens have a permission `can_edit_trades` (default `false`, set only at creation). The new endpoint answers 403 without it. Existing tokens and the tools at `/mcp` are not affected.
- [frontend] "Allow changing trades" when generating a token, and a marker for such tokens in the token list.

### Fixed
- [backend] Editing a leg of an open spread no longer marks the spread as closed.
- [backend] Merging trades keeps all tags of the merged trades. Before, every second tag was lost. Merging more than two trades at once no longer fails.

## [1.27.2] - 2026-12-24

### Fixed
- [backend] IBKR Flex sync uses the documented endpoint (`ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService`) and period parameter `p`. The old endpoint rejected syncs with a period override with "Statement could not be generated at this time" although the connection test succeeded. `tools/ibkr_cli.py` got the same fix.
- [backend] IBKR Flex client repeats a failed connection setup up to 3 times (10 s connect timeout each) and logs the underlying cause (DNS, TLS, refused) without URL or token. If IBKR stays unreachable, connection test, sync, and `/imports/flex` return HTTP 503 instead of 400. Requests that reached IBKR are still never repeated.

## [1.27.1] - 2026-12-24

### Fixed
- [backend] Later imports no longer take legs away from documented trades and their siblings when one broker execution belongs to several trades (`keep-split-legs-of-documented-trades`). The share of a documented trade stays in place, and the rest of the execution is merged into one row and distributed again on each import. Covers stocks, spreads, position flips, fills in the same second, and overwrite imports.
- [backend] Selling part of an open documented trade no longer makes the rest of the position disappear. The rest stays open as its own trade and inherits journal, playbook, rating, and tags.
- [backend] A documented trade no longer absorbs or blocks other positions of the same contract that were opened in the same second.
- [backend] A spread that is closed in several orders (for example one of two contracts first) stays open until its last contract is closed. Later closing orders are matched to the same trade instead of being reported as unmatched, and the trade shows its complete P&L once it is closed. Spreads that were marked closed too early become open again on the next import with new executions, unless they are documented.

### Changed
- [backend] Overwrite imports (`overwrite_manually_edited=true`) keep manually edited execution shares that belong to a documented trade.

## [1.27.0] - 2026-12-22

### Added
- [backend] Per-account scheduled broker sync (`add-scheduled-broker-sync`): `AccountSettings` gains `scheduled_sync_enabled` (default `false`), `scheduled_sync_time` (`07:00`), `scheduled_sync_weekdays` (Mon–Fri), `scheduled_sync_timezone` (IANA), and `scheduled_sync_lookback_days` (default `7`, range `1–30`). Unsupported brokers reject enabling with HTTP 422.
- [backend] `BrokerAdapter.supports_scheduled_sync` (default `False`; `True` for `ibkr`, `schwab`, `snaptrade`) and an in-process scheduler loop (`app/services/scheduled_sync.py`) started in the FastAPI lifespan. Due checks use the scheduled local day (DST-safe, 60-minute missed-start window across midnight), catch up to the last success plus one day (max 365 days), run accounts sequentially with a 10-minute limit, and never use `overwrite_manually_edited`.
- [backend] `broker_import_runs` table and RLS policy (`user_isolation`) recording manual and scheduled runs (`running`/`success`/`failed`), counts (`trades_created`, `executions_created`), and redacted errors separately from rolled-back imports.
- [backend] `AccountRead` exposes `last_sync_success` and `last_sync_error` (reporting `running` rows older than 30 minutes as `"Interrupted"`).
- [frontend] Automatic Sync controls in `BrokerAccountEditModal` (enable runs a connection test; pause saves without a test and keeps schedule settings; lookback sits under collapsed "Advanced options") and last sync status/error display in `PortfoliosBrokersHub`.

### Fixed
- [backend] `ImportService.import_trades()` and `fresh_start_import()` lock the account row via `AccountRepository.lock_by_id()` to prevent concurrent imports on the same account.
- [backend] `SnapTradeRemoteSync` writes only `snaptrade_last_sync_at` via atomic JSONB merge (`AccountRepository.set_settings_key`) so concurrent schedule edits are preserved.
- [backend] Mark trades as `is_manually_edited=True` across MCP `sync_trade_metadata` and `link_trade_playbook`, bulk tagging, tag-only trade updates, and open-position metadata propagation, plus a one-off migration backfill for existing documented trades.
- [backend] IBKR Flex client sends `period` as a clamped day count (`1–365`) instead of a `YYYYMMDD` date, fixes swapped error codes (`1018` rate limit, `1019` generation in progress), and polls every 10 s (max 6 attempts).
- [frontend] The broker account dialog no longer sends a Schwab token source when the stored credentials could not be loaded, and a failed manual sync refreshes the account status.

### Security
- [backend] IBKR Flex HTTP errors omit request URLs and tokens (status code only, error cause suppressed), `httpx`/`httpcore` loggers are raised to `WARNING`, and stored sync run errors and sync error responses redact account credential values and query-string secrets.

## [1.26.1] - 2026-12-20

### Fixed
- [backend] Schwab connection test with token source `remote`: the test now calls Schwab once with the token service's current token, without a forced refresh or a retry, so a manual test no longer uses up the token service's refresh budget (HTTP 429 `REFRESH_RATE_LIMITED`). The test still changes nothing on the account. When Schwab answers HTTP 401/403, the response is HTTP 400 with `detail={code: "SCHWAB_REQUEST_REJECTED", message, status_code, app_id, source}` and says that Schwab rejected the request with the token-service token (for example because the Schwab app is not subscribed to Accounts and Trading) instead of reporting an expired login. Token-service errors keep their own messages. Sync keeps its one forced refresh after a 401.

## [1.26.0] - 2026-12-20

### Changed
- [backend] `schwab_token_service_url` accepts the complete client URL copied from the token service (`<base>/v1/schwab/apps/<app_id>`); the app identifier in the URL wins over `SCHWAB_TOKEN_SERVICE_APP_ID`. A plain base URL still works. Other paths containing `/v1/schwab` (e.g. `/access-token`) are rejected with HTTP 422.
- [frontend] The Token Service URL field explains that it expects the client URL from the token service.

## [1.25.0] - 2026-12-20

### Added
- [backend] Optional Schwab token source `remote` per Schwab account (`add-schwab-remote-token-source`): an optional, external Schwab token service holds the Schwab login and hands out short-lived access tokens. The default stays `local`; local accounts work exactly as before and need no token service.
- [backend] New account properties `schwab_token_source`, `schwab_token_service_url` and `schwab_token_service_api_key` (stored encrypted, never returned), plus the settings for the app identifier (default `default`), the renewal margin (default 120 s) and the request timeout. The URL must use `https`, except cluster-internal hosts ending in `.svc` or `.svc.cluster.local`.
- [backend] Token cache with single-flight renewal, reuse of a still-valid token during short outages, a 10 s failure back-off, a `Retry-After` cooldown after HTTP 429 and one forced refresh plus retry when Schwab rejects a token.
- [backend] The Schwab status endpoint reports the token source and, in remote mode, the token-service state. Local OAuth routes answer HTTP 409 for remote accounts.
- [frontend] Token-source switch in the broker account dialogs (app key and secret for `local`, token-service URL and API key for `remote`), a remote status panel instead of the connect controls, and a dedicated message when the token service needs a new Schwab login.

### Security
- [backend] Validation errors redact all credential secrets (token-service key, Schwab app secret, IBKR Flex token, SnapTrade consumer key). A stored token-service key is only sent to the stored URL.

### Docs
- Developer and user guides describe the optional token service.

## [1.24.0] - 2026-12-14

### Added
- [backend] New **SnapTrade** broker (`snaptrade` account type) that syncs one SnapTrade brokerage sub-account per account through the existing import pipeline, using the user's own Personal key. Supports equities, options and option expiration/assignment/exercise as price-0 closes; dividends, fees and transfers are skipped, splits produce a warning. Re-syncs are idempotent.
- [backend] Best-effort execution timestamp enrichment from `/orders/v2` (up to 90 days) for brokers returning date-only SnapTrade transactions (e.g. Schwab `00:00:00Z`), with a `+1s` same-day closing-leg fallback so FIFO ordering stays accurate.
- [backend] Request signing, pagination, a per-sub-account rate limiter and `429`/5xx retry handling in `app/utils/snaptrade_client.py`.
- [backend] New endpoints under `/api/v1/portfolios/{pid}/accounts`: `GET snaptrade/credential-sources`, `POST snaptrade/sub-accounts`, `POST snaptrade/portal-url`, `PUT`/`DELETE {account_id}/snaptrade-link`. `AccountCreate.copy_credentials_from_account_id` reuses a stored key server-side.
- [backend] The SnapTrade Consumer Key is write-only: `GET .../credentials` no longer returns it and reports `stored_write_only_keys` instead; blank values on `PATCH` keep the stored key.
- [backend] A disabled or expired brokerage connection now returns HTTP `409` with `detail={code: "SNAPTRADE_AUTHORIZATION_EXPIRED", message, authorization_id}` from sync and test-connection.
- [frontend] SnapTrade support in the create/edit account dialogs (key reuse, sub-account picker, connect/reconnect in a new tab, link/unlink) and on the Import page (optional start date, full history when empty, reconnect callout).
- [docs] Added `docs/snaptrade-setup.md`, a user-guide section and updated help text.
- [db] Alembic migration adding `snaptrade` to the `accounttype` enum.

### Changed
- [backend] `AccountRepository.update_settings` now merges partial settings instead of overwriting the JSONB column, so a `sync_days` update keeps `snaptrade_last_sync_at` and vice versa.

## [1.23.0] - 2026-12-02

### Added
- [frontend] Added a **Danger zone** card at the end of Settings → General with a **Delete my account** dialog. Local accounts confirm with their password, OAuth accounts by typing their exact username. After deletion the user is signed out and lands on `/login?deleted=1` with a neutral notice.
- [backend] Account self-deletion now removes the user's object-storage files (`daily-checkins/`, `trades/`, `playbooks/` under the user id) after the database commit (best effort; failures are logged and never revert the deletion), clears the `refresh_token` cookie, and writes the PII-free audit events `user.deleted` and `user.delete_rejected`.
- [backend] `UserRead` (`GET`/`PATCH /api/v1/users/me`) now includes `provider` (`"local"` or the OAuth provider name) so the UI can pick the confirmation method.
- [docs] Documented the delete-account contract in `docs/authentication.md` and `docs/api-usage.md`, and added a "Delete your account" section to `docs/user-guide.md`.

### Changed
- [backend] **BREAKING:** `DELETE /api/v1/users/me` now requires a JSON body: `{"password": "..."}` for local accounts or `{"confirm": "<username>"}` for OAuth accounts. A wrong password returns `403` (`INVALID_CREDENTIALS`), a username mismatch or missing body returns `422` (`CONFIRMATION_MISMATCH`), and nothing is deleted. Callers without a body now get `422`; `204` on success is unchanged.
- [tests] E2E global teardown and the mobile trade-layout fixture now send the password when deleting their throwaway users.

## [1.22.0] - 2026-11-26

### Security
- [backend] Replaced the unmaintained `python-jose` with `PyJWT` for access, refresh, one-time and password-reset tokens (and the audit middleware); `python-jose` had an unpatched algorithm-confusion advisory and pulled in the vulnerable `ecdsa` package. Token format (`HS256`, claims) is unchanged, so existing tokens stay valid. `ecdsa`, `rsa` and `pyasn1` are no longer dependencies.
- [backend] Upgraded locked dependencies to fixed versions for open Dependabot advisories: `authlib` 1.9.10, `cryptography` 50.0.2, `urllib3` 2.8.0, `starlette` 1.10.0, `python-multipart` 0.0.34, `certifi` 2026.11.20, `anyio` 4.14.2, `dnspython` 2.9.2, `joserfc` 1.8.0, `idna` 3.20, `mako` 1.4.3 and `pydantic-settings` 2.16.3.
- [frontend] Upgraded locked dependencies to fixed versions: `next-auth` 4.24.15 (critical email-normalizer bypass, `getToken()` crash), `next` 16.4.6, `ws`, `js-yaml`, `brace-expansion`, `browserslist`, `source-map-js` and `@babel/plugin-transform-modules-systemjs`. No high or critical npm advisories remain for the frontend.

## [1.21.0] - 2026-11-26

### Added
- [docs] Added `docs/DESIGN.md` v2.0 (Performance-First UI System) as the mandatory single source of truth for look & feel, anchored in `AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, the frontend/UI-reviewer agent files and `docs/styleguide.md`.
- [frontend] Added guard tests `globals-theme-parity.test.ts` (every design token defined for Light and Dark) and `zero-blur-guard.test.ts` (no `backdrop-filter`, `backdrop-blur-*`, ambient orbs or `.glass-*`).

### Changed
- [frontend] Simplified the whole UI to opaque solid colors for smooth 60 FPS rendering (no blur, glass or ambient-orb effects): Layered Anthracite Dark (now the default theme, `#11141B` canvas / `#191E28` panels) and Pure White Light (`#F8F9FB` / `#FFFFFF`) with 100 % opaque surfaces, Solid Amber primary CTAs, Soft-Orange selection and opaque `.panel-float` modals and dropdowns. Layout, routing and behavior are unchanged.
- [frontend] Switched typography from Geist to `Inter` + `IBM Plex Mono` with tabular numerals on all numbers (`.font-mono`, `.tnum`).
- [frontend] Unified table and list row interactions (`.wl-row`): opaque hover, amber left edge and focus dot on selection, and `.dimmed` rows at 70 % opacity that snap back on hover.
- [frontend] Strictly separated UI focus (amber) from market signals (`success`/`danger`/`warning`); caution banners and badges now use a `1px dashed` border.
- [frontend] Charts (monthly P&L/win rate, return distribution, P&L by symbol/asset class, rolling win rate, performance analysis, dashboard equity header) now use theme tokens instead of hardcoded dark-only colors, so tooltips, grids, axes and P&L colors adapt to Light mode.
- [frontend] Replaced the app logo, favicon (`app/icon.svg`), Apple touch icon and PWA icons with the new amber hexagon logo; the maskable PWA icon now keeps the logo inside the 80 % safe zone.

### Fixed
- [frontend] Fixed unreadable white text on amber and rose buttons (`bg-primary`/`bg-destructive` with `text-white`) by using the semantic `*-foreground` tokens.
- [frontend] Fixed Tailwind opacity modifiers (`bg-primary/10`, `border-border/50`, …) being dropped on CSS-variable colors by wrapping semantic colors in `color-mix`.
- [frontend] Fixed error and warning boxes in login, registration, password reset, trade form and import form being hard to read in Light mode (hardcoded dark-only red/amber classes replaced with `surface-danger` / `surface-caution`).
- [frontend] Fixed the trade row notes button ignoring its hover highlight because of hardcoded inline colors.
- [frontend] Removed the duplicate `ThemeProvider` from `app/providers.tsx`.

## [1.20.0] - 2026-11-16

### Added
- [backend] Added the broker-neutral Trade Sensei Execution Format v1 (`tradesensei.executions`, JSON + CSV) and a `generic` broker adapter (file import only) so executions from any broker can be imported into a new `GENERIC` ("Other broker") account through the same import pipeline — FIFO matching, option combos, split adjustments and protected-trade isolation. Validation is strict and all-or-nothing (unknown fields/columns, duplicate or mixed `external_id`, and ID-strategy mismatches reject the whole file with a `{row, field, code, message}` error list).
- [backend] Added `POST /portfolios/{portfolio_id}/imports/preview` (dry-run, no writes) reporting execution identity novelty, detected vs. recorded ID strategy and split conflicts, plus `GET /imports/formats/generic` (JSON Schema) and `GET /imports/formats/generic/template.csv` (CSV template).
- [backend] Added account-scoped generic identity: raw IDs namespaced per account (`{user_id}:generic:{account_id}:x:{external_id}` / `...:f:{fingerprint}:{ordinal}`), with the ID strategy (`external_id` or deterministic fingerprint) locked on the first import and rejected on switch (`id_strategy_mismatch`) until all account trades are cleared.
- [db] Added `GENERIC` to the `accounttype` PostgreSQL enum.
- [frontend] Added the "Other broker (generic file)" account type and a preview-then-confirm import flow for `.json`/`.csv` files with a format help link and CSV template download.
- [docs] Added `docs/import-generic-format.md` (field reference, JSON/CSV examples, ID-strategy rules, limitations, conversion tips) and a "Import from other brokers" help section.

### Changed
- [backend] Introduced an internal broker adapter architecture (`app/services/brokers/`): each broker (IBKR, Schwab, generic) is one registered adapter with file-import, account-binding, remote-sync and connection capabilities plus an import policy. `ImportService` no longer branches on the broker, `BrokerService` dispatches sync and connection tests through the registry, and the upload endpoint derives accepted file extensions from it. No user-facing change: API paths, OpenAPI schemas and import results are unchanged (verified by a new golden-master import suite).
- [db] Added broker-neutral `order_id`, `net_cash` and `is_mixed_execution` columns to `broker_raw_transactions` (backfilled from `raw_data`); combo grouping and position-flip detection now read these columns instead of IBKR-specific JSON keys.

### Fixed
- [backend] An IBKR row with an empty or non-numeric `netCash` attribute no longer fails the whole import; its net cash is treated as unknown.
- [backend] Fresh-start re-import of a `GENERIC` account now releases the recorded ID strategy (the file may switch between `external_id` and fingerprint identity), reports row-level validation errors as HTTP 422, and a zero-insert generic re-import no longer locks the ID strategy.

### Removed
- [backend] Removed the unreachable legacy `parse()` import fallback, the unused `enrich_pnl_eur` parser hook and the parser factory (`app/utils/parsers/factory.py`).

## [1.19.3] - 2026-11-08

### Changed
- [config] Made the Market Data Hub provider configurable via `MARKET_DATA_HUB_PROVIDER` (and optional `NEXT_PUBLIC_MARKET_DATA_HUB_PROVIDER`), omitting the `provider` parameter by default so Market Data Hub uses its own default provider instead of hardcoding `lseg`.

## [1.19.2] - 2026-11-08

### Changed
- [config] Consolidated repository documentation and updated all GitHub and GHCR image references to `framatsch`.

### Fixed
- [infra] Added the bundled `seaweedfs` (`chrislusf/seaweedfs:4.23`) and `storage-init` services to `docker-compose.release.yml.template` and included `.env.example`, `security.json`, and the SeaweedFS image reference in GitHub release artifacts.

## [1.19.1] - 2026-11-06

### Fixed
- [frontend] Fixed the installed PWA / Chrome app always opening the Portfolio Workspace instead of the configured start page: the manifest `start_url` is now `/` so the root page resolves the user's `home_route`.

## [1.19.0] - 2026-11-06

### Added
- [frontend] Added installable Progressive Web App support: Web App Manifest, multi-resolution and maskable icons, `apple-touch-icon`, viewport/Apple web-app metadata, and a minimal service worker (`PwaRegistrar`) that bypasses `/api/*` so trading data is never stale-cached.
- [frontend] Added a mobile card list and sort dropdown for the Playbooks library below `md`, with the desktop table now wrapped in `overflow-x-auto`.

### Changed
- [frontend] Made the TopBar responsive: Home button visible on all viewports and a flexible layout with truncating `PortfolioSwitcher` so all controls fit on 375px screens.
- [frontend] Simplified Playbooks, Tags and Metrics library headers into a single compact row and let filter bars wrap on narrow viewports.

### Fixed
- [frontend] Fixed Tags and Metrics library Edit/Delete actions being unreachable on touch devices (hover-only visibility).
- [frontend] Removed the duplicate page header on the Playbooks library page.

## [1.18.1] - 2026-10-31

### Added
- [frontend] Added collapsible panels across Trade Detail cards (Performance, Execution Summary, Qualitative Metadata, Journal, and Quick Notes) with preserved state and metadata summary when collapsed.
- [frontend] Added mobile chart maximize overlay with inline restore control, body scroll locking, and keyboard trade navigation suppression.

## [1.18.0] - 2026-10-31

### Added
- [frontend] Added mobile trade detail tabs (`Overview`, `Journal`, `Executions`) with preserved chart and journal state, plus compact header KPIs for P&L, Realized R and Return %.
- [frontend] Added mobile execution-leg cards with editing and action menus, touch-visible journal, screenshot and quick-note controls, and a fixed `Save`/`Cancel` bar for unsaved journal changes.
- [frontend] Added a mobile trade card list with sorting, selection mode, a fixed bulk-action bar, compact pagination, and a tabbed filter sheet with live filtering and saved-view actions.
- [frontend] Added `Previous`/`Next` navigation through filtered, sorted trade lists across pages on all viewports, with position indicators, `←`/`→` shortcuts, unsaved-journal confirmation, and `Back to Trades` restoring filters, sort and saved views.

### Fixed
- [frontend] Fixed legacy lint and TypeScript errors by stabilizing hooks, synchronizing form drafts safely, and correcting DTO types.
- [tests] Fixed stale unit-test contracts, navigation-sensitive Logout assertions, ambiguous Reporting filter selectors, and root Playwright SDK resolution so standard E2E runs no longer require temporary runtime aliases.
- [frontend] Fixed `npm run lint` compatibility with Next.js 16 by replacing `next lint` with the ESLint CLI and flat configuration.

## [1.17.0] - 2026-10-25

### Added
- [frontend] Unified `Save` (persists changes and stays in edit mode, bound to `Cmd/Ctrl + S`) and `Save & Close` (persists changes, exits edit mode, and strips `?edit=true`) buttons in both Playbook and Market Check-in detail headers.
- [frontend] Entry-based `< Previous Entry` and `Next Entry >` navigation buttons in the Market Check-in detail header to jump between existing check-in entries.
- [frontend] Mobile segmented pane switcher (`Document` | `Details & Media`) on `< lg` viewports for both Playbook and Market Check-in detail views.
- [frontend] Desktop `Split` (side-by-side Write + Preview) tab and auto-growing Markdown editor in Playbook and Market Check-in detail views.

### Changed
- [frontend] Redesigned Playbook detail/editor (`PlaybookEditorClient`) and Market Check-in detail/editor (`CheckinDateClient`, `CheckinForm`) into a unified full-width Document-First two-column layout (Left Main Pane for Markdown documentation; Right Side Pane for Tags/Annotations, 16:9 visual chart thumbnails, and External/News Links) with natural page scrolling.

### Fixed
- [frontend] Eliminated nested `overflow-hidden` scroll traps in the Playbook Markdown view/editor so long strategy documents scroll naturally with the page.
- [frontend] Persisted buffered tags and annotations immediately after creating a new Market Check-in entry.
- [test] Stabilized Playwright E2E test suite by reading `seed-state.json` dynamically after `globalSetup`, isolating IBKR import test accounts, preserving auth tokens on context resets, and aligning selectors with updated Global Library and Trade Detail UI components.

## [1.16.5] - 2026-10-18

### Fixed
- [frontend] Preserved multiple `Set-Cookie` headers in the Next.js API reverse proxy (`/api/proxy/[...path]`) using `getSetCookie()` and `Headers.append()` so the `refresh_token` cookie on OAuth/OIDC callbacks is no longer overwritten by `tradesensei_session`.

## [1.16.4] - 2026-10-11

### Added
- [frontend] Collapsible `PlaybookFilterBar` with quick status tabs (Active, Inactive, All), tag selection, and text search.
- [frontend] Interactive active/inactive status toggle switch in the Playbook overview table.
- [frontend] Active/Inactive status toggle in the Playbook Editor header toolbar.
- [frontend] Playbook overview table sorting by Name, Status, and Created date.

### Changed
- [frontend] Removed row-level delete button from the Playbook overview table to prevent accidental dissociation of historical trades (permanent deletion remains available inside the Playbook Editor).
- [frontend] Playbook selection in trade qualitative metadata panel now excludes inactive playbooks for new selections while preserving and labeling existing assignments.
- [config] Migrated env-protection plugin to `hooks.json` format in `.agents/hooks/`.

## [1.16.3] - 2026-09-14

### Fixed
- [backend] Fixed OIDC silent token refresh failure by setting the refresh token cookie path to `/` instead of `/api/v1/auth`, allowing the frontend proxy to correctly send the cookie.
- [frontend] Explicitly added `credentials: "same-origin"` to the fetch call in the API interceptor to ensure the refresh token cookie is always sent.

## [1.16.2] - 2026-09-09

### Fixed
- [frontend] Fixed trade detail "Correct Trade" menu being cut off by its parent container by applying `overflow-visible`.
- [frontend] Enhanced `InlineNumberField` discoverability for Stop Loss and Take Profit with a dashed underline and persistent pencil icon so it's clearly identifiable as editable.

## [1.16.1] - 2026-09-08

### Fixed
- [frontend] Disabled automatic background fetching (`refetchOnWindowFocus`) on tab switch and implemented a silent token refresh in the API interceptor to prevent unexpected 401 logouts and data loss in inactive tabs.

## [1.16.0] - 2026-09-07

### Added
- [frontend] Import dialog now automatically pre-selects the account if the user's portfolio only contains a single active account.

### Changed
- [frontend] Unified import dialog (Schwab/IBKR) date selector redesigned: replaced toggle buttons and progress bar with a compact, stateful dropdown for date presets ("Last 30 days", "YTD", etc.) alongside an always-visible date picker.
- [backend] Expanded `FlexFromDatePreset` in `AccountSettings` to natively support dynamic date presets (`"7d"`, `"30d"`, `"90d"`, `"180d"`, `"360d"`, `"mtd"`) alongside `"ytd"` and `"custom"`. These presets are now saved dynamically when a user updates their account settings.

## [1.15.0] - 2026-09-07

### Fixed
- [backend] Broker re-import now closes previously stuck metadata-protected open positions in place, preserving notes/tags/journal while recomputing aggregate trade fields; this correction can change historical performance metrics and equity-curve history on the next qualifying import.
- [backend] Added a Schwab zero-insert self-heal trigger: if an open metadata-protected trade has an absorbable unlinked execution on the same contract, import now forces a projection rebuild instead of returning a no-op, so pre-fix stuck positions close on the next sync. Unresolved manual-standin contracts are excluded to keep no-op imports fast.

## [1.14.0] - 2026-08-24

### Changed
- [backend] Unified IBKR ingestion paths: `/imports/flex` and IBKR file upload now both delegate to `ImportService.import_trades()`, and `FlexImportService` now acts as a pure Flex API fetch client.
- [backend] Renamed `ImportService.import_file()` to `ImportService.import_trades()` across backend services, routes, and tests while preserving the public `ImportResult.filename` field.

### Added
- [docs] Added broker ingestion architecture rule in `AGENTS.md` requiring every broker ingestion path (upload/sync/API pull) to terminate in `ImportService.import_trades()`, with `_sync_schwab` as reference implementation.
- [docs] Documented that IBKR Flex API import and IBKR file upload are behaviorally identical and both create raw transactions and linked executions.
- [tests] Added comprehensive integration coverage for split-file COMBO lifecycle and execution linking.
- [tests] Added integration coverage proving the IBKR sync path creates linked executions, is idempotent, matches file-upload results, preserves protected trades, and skips the projection rebuild on a no-op second sync.

### Fixed
- [backend] Removed an in-process retry loop around IBKR Flex `SendRequest` calls. Retrying a "please try again shortly" response within seconds was found to itself trigger IBKR's stricter "Too many failed attempts" account-level lockout; transient Flex errors and rate limits now surface immediately as HTTP 503 (`/broker/sync/{account_id}` and `/imports/flex`) instead of being silently retried.
- [backend] `POST /imports/flex` now handles parse/account-mismatch/unexpected errors from the shared import pipeline the same way `POST /imports/upload` does (400/422 instead of an unhandled 500).

## [1.13.0] - 2026-08-15

### Added
- [backend] Added protected-trade rebuild isolation signal `has_unlinked_executions` to `TradeRead` and exposed optional `has_unlinked_executions=true` filtering on `GET /api/v1/portfolios/{portfolio_id}/trades`.
- [frontend] Added trade-detail notice and trade-list filter toggle for protected trades with unlinked executions, including URL/saved-view serialization support.

### Fixed
- [backend] Added regression coverage for protected-trade rebuild isolation behavior (unlinked execution reporting, protected execution backfill exclusion, orphan suppression on protected contracts, and merge-protection invariants).
- [docs] Documented `has_unlinked_executions` semantics and trade-list filter usage in `docs/api-usage.md`.

## [1.12.0] - 2026-08-14

### Changed
- [frontend] Unified visual style across Trading Log and Checkin components by enforcing `.solid-card` as the standard container format.
- [frontend] Aligned `CheckinSidebar` layout, widths, headers, and hover states to perfectly match `TradingLogSidebar`.
- [docs] Updated UI `styleguide.md` to deprecate `.radiant-card` and establish `.solid-card` as the mandatory card component format.

## [1.11.0] - 2026-08-14

### Added
- [frontend] Added clickable sorting functionality to `ExecutionLegsTable` column headers.

### Fixed
- [frontend] Fixed `ExecutionRow` context menu cutoff at the bottom of the viewport by using Radix UI DropdownMenu for robust collision detection and positioning.

## [1.10.0] - 2026-08-11

### Added
- [frontend] Replaced legacy corporate action warning banner with a clean, tooltip-enabled split icon in the Trade Detail header.

### Fixed
- [backend] Fixed trade aggregation to persist split-adjusted `quantity` and `entry_price` to the database after corporate actions, and ensured manual execution splits correctly apply corporate action ratios when re-aggregating the trade.

## [1.9.1] - 2026-08-09

### Added
- [tools] New `ibkr_cli.py` CLI tool for fetching trades via IBKR Flex Query API with `--since` support and robust retry logic.

## [1.9.0] - 2026-08-09

### Added
- [docs] Finalized and archived OpenSpec `execution-metadata-protection-hardening` with updated specifications for user-metadata overwrite protection during broker imports.

### Fixed
- [backend] Fixed execution symbol-change spec to match implemented behavior — the execution's own trade re-aggregates under its new symbol, and a same-account old-symbol sweep runs as a safety net, not a two-chain split.
- [backend] Added regression guard ensuring broker sync's `FlexImportService` does not surface successful creates as false warnings.
- [backend] Added audit middleware `skip_audit` unit test to guard against double-audit regressions on `DELETE /executions/{id}`.
- [backend] Removed tautological broker service test and fixed `AsyncMock` → `MagicMock` for synchronous audit method.
- [backend] Fixed PEP 257 docstring violations in execution and flex-import test suites.

## [1.8.3] - 2026-07-29

### Fixed
- [frontend] Fixed the Chart Component Refresh Icon to match the spec by using the exact title "Refresh" instead of "Force Refresh Data".
- [backend] Fixed critical data loss bug where broker sync (Schwab/IBKR) wiped out trade metadata. Implemented stable `UPSERT` matching logic in `ImportService` using `broker_conid` and `opened_at` to preserve user metadata during sync.
- [backend] Fixed Schwab OAuth refresh token persistence by ensuring the database session is committed after token rotation.
- [tests] Fixed E2E test `chart-cache-refresh.spec.ts` navigation issues.
- [backend] Fixed CI lint checks by disabling `respect-gitignore` for Ruff to align remote and local environments.

## [1.8.2] - 2026-07-29

### Changed
- [backend] `DELETE /api/v1/market-data/cache` now performs a global unconditional wipe of all cached prices across all users, rather than filtering by the current user's traded symbols.
- [frontend] Updated the "Clear Cache" button in General Settings with a "Danger" warning to clarify that it clears market data for all users platform-wide.

## [1.8.1] - 2026-07-28

### Added
- [frontend] Added interactive display options dropdown to `TradeChart`, allowing users to independently toggle Entry/Exit Price Lines, Execution Marker Arrows, and Volume histogram.
- [frontend] Added volume histogram rendering to `TradeChart`, utilizing volume data provided by the Market Data Hub.
- [frontend] Added native `lightweight-charts` crosshair implementation (CrosshairMode.Normal) mimicking TradingView style with dashed lines and axis labels.

### Fixed
- [frontend] Removed aggressive CSS cursor override that was breaking axis resizing functionality (`ew-resize` and `ns-resize`) in lightweight-charts.
- [frontend] Enhanced silent fallback detection in `TradeChart` to accurately detect missing intraday data (e.g. LSEG daily fallbacks) and trigger the "No Market Data Available" empty state appropriately.

## [1.8.0] - 2026-07-27

### Added
- [backend] Added `POST /api/v1/portfolios/{portfolio_id}/executions/{execution_id}/link-broker-transaction` endpoint to link manual execution legs (`origin='manual'`) to raw broker transactions (`BrokerRawTransaction`), setting `source_id` and suppressing re-imports.
- [backend] Added derived `has_conflict` boolean field to `TradeRead` schema, automatically computed during trade aggregation when an unlinked manual leg duplicates an imported leg.
- [frontend] Added manual execution linking UI with broker raw transaction picker dialog, trade detail conflict warning banner, and visual conflict leg highlighting in execution tables.

### Changed
- [backend] Extended execution overwrite protection so that patching split or merged executions sets `user_modified=true`, ensuring user edits are preserved during broker re-imports unless explicitly overwritten.
- [backend] Hard-deleting a linked manual execution automatically releases its underlying `BrokerRawTransaction` (`suppressed=false`) in the same database transaction.
- [frontend] Updated import overwrite setting label to "Overwrite user modifications" with updated help text covering edited trades and execution legs.

### Fixed
- [backend] Fixed unintended loss of trade metadata (journals, tags, playbooks, quick notes) during broker syncs. Modifying trade metadata now explicitly marks the parent trade as `is_manually_edited=True`, preserving user inputs from being wiped during re-imports while allowing metrics updates.

## [1.7.0] - 2026-07-24

### Added
- [frontend] Added "Quick Notes" workflow with inline table inputs and timeline view. Quick notes capture point-in-time observations (e.g. emotions, order updates) during the trade.
- [frontend] Added "Import Quick Notes" button to the Qualitative Metadata panel to append timeline notes directly to the final trade journal.
- [backend] Added `emotion` field to `TradeNote` model and schemas.
- [backend] Added MCP get-by-ID read tools: `get_trade` (with embedded quick notes), `get_checkin`, `get_taxonomy`, and `get_annotation_definition`.
- [backend] Added MCP quick-note write tools `add_trade_note`, `update_trade_note`, `delete_trade_note`, and a journal edit tool `update_trade_journal` (replace/append) for single-trade granularity.
- [backend] Added MCP binary attachment tools `get_trade_attachments` and `get_playbook_attachments`, returning image bytes as base64 MCP image content blocks (default) or presigned URLs, bounded by a per-call attachment limit and a per-image inline size cap.
- [backend] Added MCP tool `link_trade_playbook` to set or clear a trade's linked playbook.
- [backend] Added `StorageService.download_file_by_storage_ref()` and extended the MCP JSON-RPC dispatcher to support non-text (image) content blocks in `tools/call` results.
- [docs] Documented the new MCP tools and example prompts in `docs/mcp-client-integration.md`.

### Changed
- [frontend] Refactored `QualitativeMetadataPanel` to be always editable, removing the explicit "Edit" button for a more seamless journaling experience.
- [frontend] Updated text placeholders across the trade detail view to clearly distinguish between point-in-time Quick Notes and the final post-trade Journal.

## [1.6.1] - 2026-07-19

### Fixed
- [tools] Fixed `schwab_cli.py` to support running from any directory by checking the current working directory for `.env` and outputting files to `Path.cwd()` by default.

## [1.6.0] - 2026-07-19

### Added
- [backend] Added strongly-typed option fields (`strike`, `expiry`, `option_type`) to `LogicalExecution` and `BrokerRawTransaction`, derived from the OCC symbol at import and backfilled for existing legs.
- [frontend] Option Leg Contract Details — Strike/Type/Expiry columns in the execution legs table and human-readable contract labels in the summary card, for both single-option and COMBO trades.
- [backend] Added robust OAuth connect flows for Charles Schwab (paste mode and callback mode) with refresh token rotation and 7-day expiry handling.
- [frontend] Replaced static Schwab credentials input with an OAuth flow in settings, supporting both seamless redirect callbacks and fallback paste methods.
- [backend] Added `DELETE /api/v1/portfolios/{portfolio_id}/accounts/{account_id}/trades` clear-trades endpoint with destructive acknowledgement, ownership-safe 404 behavior, and deletion counts.
- [frontend] Added account Danger Zone clear-trades modal/action with typed confirmation and success toast.
- [frontend] Added broker-capability-driven import date-range control used across IBKR and Schwab.

### Changed
- [frontend] Unified import sync date-range UX while preserving broker-specific request shape (`from_date` for IBKR, `days` for Schwab).
- [docs] Added `docs/api-usage.md` and documented the new clear-trades endpoint and unified import date-range behavior.

### Fixed
- [security] Fixed IDOR vulnerabilities by replacing implicit ownership propagation with explicit authorization guards across Checkin, Taxonomy, Playbook, Portfolio, and Account services.
- [frontend] Restored UI consistency with strict Tailwind design tokens, resolving dark mode regressions, alignment issues, and text-overflow edge cases.
- [test] Fixed Playwright E2E test flakiness caused by `global-teardown` state-leaks, strict mode selector violations, and stale locators.
- [test] Fixed Python unit test failures in `test_broker_service.py` related to `AsyncMock` and asynchronous context managers.
- [backend] Combo position matching now handles the case where the user scales into the same spread via two or more separate broker orders and closes them together in one order: each opening order is matched FIFO and produces its own closed trade (with the closing legs split proportionally), instead of being incorrectly merged into a single combined position.
- [backend] Fixed unbounded trade duplication on repeated (non-cleared) re-imports whenever the account had any open combo position: the "delete all trades and rebuild" safety net was being skipped for the whole account instead of just the open combo's trades, causing fragmented/split single-instrument trades to be re-inserted as duplicates on every import.

### Removed
- [frontend] Removed the file-coupled Fresh Start affordance from `ImportForm` in favor of account-level clear-trades.
- [frontend] Removed the chart-local option overlay (strike lines, option chips, per-leg entry/exit markers, expiry line, and the "Chart layers" toggle popover) that was added alongside Option Leg Contract Details. Contract details are shown on the trade detail page only (execution legs table / summary card), not on the chart.

## [1.5.0] - 2026-07-17

### Added
- [backend] Cross-import COMBO seed/update flow: later IBKR closing-only imports now close the existing open COMBO trade (`db_trade_id`-based update) instead of creating duplicates
- [backend] `open_close` field on `LogicalExecutionRead` and `BrokerRawTransactionRead` schemas — exposes the O/C indicator derived by the broker parser at the API level
- [test] Integration coverage for split-file COMBO lifecycle (open-only import A + close-only import B) and DB-vs-ground-truth P&L anchor on `combo_positions.xml`

### Changed
- [frontend] Regenerated OpenAPI client (`frontend/lib/api/`) to include `LogicalExecutionRead.open_close` in generated types
- [docs] Clarified import behavior glossary entry: IBKR multi-leg option orders are grouped as COMBO trades with leg-level Open/Close markers while preserving aggregate P&L
- [backend] **BREAKING** Consolidated playbook content to a single markdown `description` field, removed legacy `content_markdown` storage, and removed MCP `rules` input from strategy playbook create/update
- [backend] Added MCP `sync_playbook_metadata` and extended `update_strategy_playbook` with optional additive `taxonomy_ids`; `get/list_strategy_playbooks` now include assigned taxonomies
- [frontend] Playbook editor save/load now uses `description` only; removed `content_markdown` usage in playbook payload types

### Fixed
- [backend] Replaced deprecated FastAPI `HTTP_*` status constants with modern `*_CONTENT` / `*_TOO_LARGE` variants across validation and upload error responses

## [1.4.0] - 2026-07-15

### Added
- [tools] New `schwab_cli.py` CLI tool for downloading Schwab positions and transactions
- [backend] Account-number matching for Schwab imports — auto-selects single account, aborts on mismatch
- [backend] On-the-fly split-adjustment of execution prices and quantities via `CorporateAction` records
- [frontend] Archive/unarchive actions and "Show Archived" toggle in Tags and Metrics library pages
- [backend] Cascading hard-deletion (`?force=true`) for taxonomy and annotation definitions

### Changed
- [backend] Execution APIs now return split-adjusted `price`/`quantity` plus raw `raw_price`/`raw_quantity` fields for execution marker consumers
- [frontend] Trade chart execution marker labels now prefer adjusted values and fall back to raw values when adjusted data is unavailable
- [backend] Introduce `STORAGE_PROXY_URL` as the primary presign host setting while keeping `STORAGE_PUBLIC_URL` as a backward-compatible alias
- [infra] Update local/prod compose defaults to prefer `STORAGE_PROXY_URL`; frontend `NEXT_PUBLIC_STORAGE_ACCESS_MODE` now defaults to `proxy` everywhere
- [backend] Schwab JSON importer now accepts only the wrapped `{accounts: [...]}` format; legacy top-level array format removed
- [backend] Schwab online sync reimplemented via Transactions API + shared `SchwabJSONParser` pipeline; removed `SchwabOrderNormalizer`

### Fixed
- [frontend] Remove storage proxy/upload fallback workarounds and restore deterministic proxy behavior for uploads and image reads
- [docs] Update object storage docs with `STORAGE_PROXY_URL` semantics and `STORAGE_PUBLIC_URL` deprecation guidance
- [backend] Schwab JSON parser now derives trade direction from `positionEffect` + `amount` sign for real Schwab equity exports

## [1.3.6] - 2026-06-24

### Fixed
- [frontend] Use dynamic viewport height (`h-[100dvh]`) for mobile browsers to prevent bottom UI cutoff
- [api] Fix 422 Unprocessable Content error on `/api/v1/checkins/filters` by reordering FastAPI router inclusions
- [frontend] Fix accidental form submission in CheckinLightbox zoom controls and add touch-pan support for zoomed images on mobile Safari
- [frontend] Fix root page blank screen and Safari Private Mode `localStorage` hydration crashes
- [frontend] Fix root page hardcoded redirect to `/dashboard`, now correctly redirects to the user's configured `home_route`

## [1.3.5] - 2026-06-24

### Added
- [frontend] Render assigned tags (colored pill badges) instead of description in the playbook library overview table
- [backend] Embed `taxonomies` in `PlaybookRead` response — list endpoint now returns tags in a single query via `selectinload` (no N+1)

### Fixed
- [frontend] Fix image previews not loading on mobile devices — presigned S3/SeaweedFS URLs are now tunnelled through `/api/storage-proxy` when the storage host is not reachable by the browser directly (localhost, `*.cluster.local`, RFC-1918 IPs)
- [frontend] Fix file uploads failing after storage port was closed — `PUT` requests to presigned upload URLs now go through the same proxy
- [frontend] External storage URLs (real S3, CloudFront) bypass the proxy and go directly to the browser — no performance overhead for cloud deployments
- [infra] Remove `STORAGE_ENDPOINT_URL` / `STORAGE_PUBLIC_URL` from frontend container env — proxy routing is now self-contained with no configuration required
- [infra] Remove SeaweedFS port 8333 host binding — storage is internal-only; all access goes through Next.js proxy

## [1.3.4] - 2026-06-23

### Fixed
- [backend] Resolve all ruff lint errors across the codebase
- [backend] Apply ruff format to 22 files for consistent code style
- [frontend] Add missing `taxonomies` field to `Playbook` TypeScript interface
- [tests] Skip flaky performance smoke test in CI to improve pipeline reliability

## [1.3.3] - 2026-06-22

### Fixed
- [infra] Route all file uploads and image downloads through Next.js `/api/storage-proxy` — SeaweedFS port 8333 no longer needs to be publicly exposed
- [infra] Fix `ECONNREFUSED 127.0.0.1:8333` in Docker: set `STORAGE_ENDPOINT_URL` and `STORAGE_PUBLIC_URL` to internal `seaweedfs:8333` hostname in both backend and frontend containers
- [backend] Sanitize S3 key filenames in storage service — replace spaces and special characters with underscores to prevent `SignatureDoesNotMatch` 403 errors on presigned PUT URLs
- [frontend] Add missing `storageUploadUrl` import in `PlaybookEditorClient` that caused playbook image uploads to fail silently
- [backend] Fix `MissingGreenlet` crash on `PATCH /playbooks/{id}` by eager-loading `taxonomy_assignments` after flush in `playbook_repository.update`
- [backend] Fix same `MissingGreenlet` risk in `playbook_repository.get_by_id` and `create` by adding `selectinload` for `taxonomy_assignments`

## [1.3.2] - 2026-06-21

### Added
- [backend] Add MCP taxonomy and annotation definition CRUD support
- [docs] Add OpenSpec proposal, design, specs, and tasks for MCP taxonomy and annotation CRUD

### Fixed
- [frontend] Fix mobile sidebar overlay layout for trades, check-ins, and playbooks
- [backend] Resolve strict mypy errors in metadata repositories and correlation scope validation

## [1.3.1] - 2026-06-07

### Fixed
- [frontend] Add `color-scheme: light/dark` and native `<option>` element dark mode theming to globals.css

## [1.3.0] - 2026-06-06

### Added
- [backend] Checkin metadata: annotation filtering, taxonomies, MCP tools, and archive support
- [frontend] Annotation filtering and checkin metadata UI with taxonomy browser
- [frontend] Checkin filters and saved views with persisted filter state
- [frontend] Metrics/tags library UX improvements with usage indicators

### Changed
- [backend] Migrate AnnotationDefinition scope to comma-separated tokens
- [backend] Replace 'both' scope with explicit comma-separated scope tokens
- [frontend] Align CheckinFilterBar with Trade/Workspace paradigm
- [frontend] Format checkin dates and remove media filter

### Fixed
- [backend] IDOR vulnerability on assignment count endpoints
- [backend] normalize_scope empty guard and scope filter validation
- [backend] Update test suite for comma-separated scope format
- [frontend] Blocker, a11y, design system, and quality fixes (Round 2)

### Removed
- [backend] Committed development artifacts

## [1.2.5] - 2026-06-03

### Added
- [frontend] Lightbox image viewer now supports drag-to-pan and mouse wheel zoom navigation
- [docs] OpenSpec plan created for saved check-in filters
- [backend] Add `screenshot_keys` field to `DailyCheckinRead` schema to expose raw storage references alongside presigned URLs

### Fixed
- [backend] Fixed image URL validation bug during check-in updates that caused screenshot keys to become corrupted
- [frontend] Prevented page reload/navigation when saving check-in updates, showing a toast instead
- [frontend] Timeline text is now properly truncated to prevent overly long notes from breaking the layout
- [frontend] Split screenshot state into storage keys and preview URLs to prevent PATCH failures
- [frontend] Fixed URL parsing in `useScreenshots` to strip query params from presigned URLs before extracting filename
- [frontend] Replaced `TradeImageGallery` grid with compact inline thumbnails in Timeline view
- [backend] Removed dead file-upload code (`StaticFiles` mount, `upload_dir` config, `_screenshot_dir` method)

## [1.2.4] - 2026-06-02

### Changed
- [backend] Upload endpoint responses now return `{presigned_url, key}` instead of full `public_url`.
- [frontend] Updated upload hooks to store the image `key` (`{bucket}/{key}`) instead of the full URL.
- [backend] List and get API endpoints for trades, check-ins, and playbooks now generate temporary, short-lived presigned GET URLs dynamically.

### Security
- [backend] Migrated storage references to remove public hostnames; domain models now store generic `{bucket}/{key}` keys.
- [backend] Read access to images now explicitly requires authentication.

## [1.2.3] - 2026-05-31

### Added
- [frontend] News links now render prominently in Check-in Timeline and Gallery views with domain badges
- [frontend] TradingView chart links styled as distinct blue chips with icon in Check-in overviews

### Fixed
- [frontend] External links inside clickable check-in cards no longer trigger card navigation (`stopPropagation`)

### Changed
- [frontend] Market index badges in Timeline view now use primary colors and bold text for better visibility
- [frontend] Renamed "TradingView" column/placeholder to "External Link" in Check-in settings to reflect generic use

## [1.2.2] - 2026-05-31

### Fixed
- [frontend] Sidebar toggle (Cmd+B / button) now works on Trading Log and Market Check-in views — extracted shared sidebar state into Zustand store so child layouts respond to toggle
- [frontend] Checkin news links auto-prepend `https://` when no protocol is present
- [frontend] Checkin tag button active state uses primary colors instead of muted
- [backend] Replace `passlib` with direct `bcrypt` calls for password hashing — removes outdated dependency

### Changed
- [backend] Remove unused `market_phase` regex validation in DailyCheckinService (field is already validated for empty/whitespace)

## [1.2.1] - 2026-05-31

### Added
- [frontend] Taxonomy and Annotation managers synced with backend repositories (full CRUD via API)
- [frontend] Color-coded taxonomy chips with `color_hex` rendering and icon display in TaxonomySelector
- [frontend] Configurable chart interval (weekly, monthly, quarterly, yearly) in user settings with GeneralSettings UI
- [frontend] 1-week (1w) interval option in TradeChart time range selector
- [db] Seed default market indexes (SPX, NDX, DAX) for existing users via Alembic data migration

### Fixed
- [frontend] Fix undefined `isPending` variable reference in TaxonomyManager (use correct mutation pending states)
- [frontend] Fix DynamicIcon interface type conflict with LucideProps `name` prop
- [test] Fix broken `scalar_one()` query syntax in two backend tests (missing `.where()` clause)

### Changed
- [frontend] Add AGPLv3 license headers to multiple frontend components

## [1.2.0] - 2026-05-30

### Added
- [backend] Return distribution histogram endpoint `POST /analytics/return-distribution` with equal-width binning
- [backend] Status-based dashboard filter (`open`/`closed`) replacing boolean `include_open_trades` in `DashboardFilterConfig`
- [frontend] GitHub repository link and license display in AboutModal
- [frontend] Metric help tooltip for open/closed trade status filter
- [frontend] Help content for analytics and reporting page
- [test] Test suite for `showOpenTrades` hook and `TradesPageClient` open-trades toggle
- [test] User API integration tests for MCP session ownership validation

### Fixed
- [backend] MCP SSE security — reject cross-user `POST /mcp/messages` with HTTP 403 by storing `(user_id, queue)` in `_ACTIVE_STREAMS`
- [backend] `show_open_trades` default type: corrected from string `'False'` to boolean `false`
- [frontend] Race condition in `TradesPageClient`: defer `enforceClosedStatus` until settings are fully loaded to prevent incorrectly stripping `?status=open` during placeholder phase
- [frontend] Empty scatter plot rendering when analytics return no data
- [frontend] Calendar day click now correctly applies date range filters
- [frontend] Workspace filter bar migrated from `includeOpenTrades` boolean to `status` enum (`open`/`closed`/`null`)

### Removed
- [backend] Model Book entity — removed API routes, service, repository, Pydantic schemas, and ORM model
- [frontend] Model Book UI components (`ModelBookCard`, `ModelBookView`, `ModelBookFilterBar`, `StarButton`) and hooks (`useCheckinModelBook`, `useModelBookEntries`, `useTradeModelBook`)
- [db] Dropped `is_modelbook` column from `trades` and `daily_checkins` tables via Alembic migration
- [frontend] Trade status setting (`show_open_trades`) removed from FeaturesSettings — replaced by global `useShowOpenTrades` hook

## [1.1.2] - 2026-05-27

### Fixed
- [frontend] Rename `tag_ids` to `taxonomy_ids` in all filter components, hooks, and API client types to match backend naming

## [1.1.1] - 2026-05-23

### Added
- [dev] Introduce Gemini CLI commands for OCR workflow and Antigravity integration

### Changed
- [frontend] PlaybookEditorClient: add view/edit mode separation with `?edit=true` query param, delete playbook button, read-only preview mode hides edit controls, empty state indicators for images/links
- [frontend] CheckinForm: major rework of taxonomy mapping and form layout
- [frontend] QualitativeMetadataPanel: enhanced metadata display panel for trades

### Fixed
- [frontend/backend] Resolve taxonomy filtering: map `tag_ids` to `taxonomy_ids` consistently across all filter bars, forms, and queries
- [backend] DashboardFilterConfig schema now accepts `include_open_trades` parameter
- [backend] AnalyticsRepository and AttributionRepository correctly include open trades in metrics
- [frontend] `useTrades` hook correctly populates `taxonomy_ids` in API queries
- [frontend] Correlation dashboard and workspace filter bars use correct taxonomy field names
- [backend] Add `source_id` and `is_mixed_execution` columns to migration chain, drop cash transactions table

## [1.1.0] - 2026-05-18

### Added
- [core] MCP API SSE streaming with sorting support
- [mcp] Add `list_portfolios` and `list_accounts` MCP tools
- [frontend] Form improvements for playbook updates
- [mcp] License headers and cleanup

### Fixed
- [backend] IBKR FIFO P&L pipeline — 4 bug fixes with synthetic test harness
- [backend] Audit middleware request-body deadlock in tests
- [backend] Catch `httpx.ConnectTimeout` in OIDC login and callback endpoints
- [test] Fix 7 stale test failures after refactoring
- [infra] Split storage-init from compose startup to prevent CI teardown failure
- [infra] Add `workflow_dispatch` trigger to Discord notification

### Removed
- [backend] Remove cash transactions and tax/Anlage-KAP feature entirely

### Docs
- [docs] Add more MCP prompt examples
- [docs] Transition project to Dual-Licensing model (AGPLv3 + CLA)

## [1.0.0] - 2026-05-14

Initial stable release. Complete trading analytics platform with portfolio management, daily check-ins, structured metadata system, playbook strategy hub, MCP integration, and comprehensive reporting.

### Added
- [core] Portfolio core data model with full CRUD, colour chip picker, default portfolio selector
- [core] Three-pillar architecture: Portfolio Workspace, Trading Log, Market Check-in
- [core] App state management with BentoMenu context switcher and Zustand slices
- [core] Centralized taxonomy and annotation metadata system (2x2 matrix for trades/check-ins)
- [core] Playbook Strategy Hub with taxonomies, file attachments, and external links
- [core] Structured daily check-in system with market index association and mini calendar
- [core] Reporting Hub & Analytics UI with performance metrics and attribution visualization
- [core] Metadata Correlation Dashboard with scatter plots, heatmaps, and box charts
- [core] Model Book cross-entity gallery (trades + check-ins side-by-side)
- [core] MCP integration with PAT authentication and domain tools
- [core] Self-hosted object storage (SeaweedFS) for local deployments
- [core] Default metadata seed on user registration
- [core] Frontend API client migration from Axios to OpenAPI-generated hey-api SDK
- [core] Centralized help system with consistent tooltips

### Changed
- [ui] Trade Detail page redesigned with qualitative metadata panel
- [ui] New Trade Form redesigned for 2x2 metadata architecture
- [ui] Portfolio Workspace overhauled with isolated routes and performant widgets
- [ui] Settings Hub consolidated into centralized settings module
- [backend] Legacy tags/market_phase/checkin_field tables and endpoints removed
- [backend] Reporting layer decoupled from trade ledger
- [backend] Object storage and MCP server infrastructure

### Fixed
- [ui] Multiple OCR review findings across rounds 2, 3, 4/5
- [ui] TradeChart 'Up to Entry' mode cutoff
- [ui] Execution Leg Editor — full field editing and broken loading state
- [backend] Split-aware execution linking with FIFO aggregator
- [backend] Annotation input step values for int/float types
- [infra] Stabilized E2E tests with robust Playwright locators

## [0.27.1] - 2026-04-30

### Added
- [backend] Convert `if/else` assignments to ternary expressions across core services and parsers for conciseness (Ruff SIM108)

### Changed
- [backend] Increase Ruff `line-length` to 160 to reduce unnecessary multi-line wrapping in Python code

## [0.27.0] - 2026-04-30

### Added
- [frontend] Portfolios tab in Settings — full CRUD for portfolios with colour chip picker, default portfolio selector, and Danger Zone (data wipe)
- [frontend] Look & Feel settings tab — chart display defaults (`chart_candles_before`, `chart_candles_after`, `chart_show_post_exit`) stored in user settings
- [backend] Introduced the `Portfolio` entity with `id`, `name`, `base_currency`, and `color_hex`, plus user-scoped CRUD endpoints at `/api/v1/portfolios`.
- [frontend] Added `appContextStore` Zustand slice — Portfolio Workspace / Global Library / Market Check-in mode, persisted to localStorage
- [frontend] Added `portfolioStore` Zustand slice — persists `activePortfolioId` to localStorage
- [frontend] Added `TopBar` with `BentoMenu` (nine-dot context switcher), context-aware `PortfolioSwitcher` (colour chip + name), and `UserBadge`
- [frontend] Added `EmptyPortfolioGate` for first-time users with no portfolios
- [frontend] Added Global Library context at `/dashboard/library` (Playbooks, Tags)
- [frontend] Added Market Check-in placeholder at `/dashboard/checkin`

### Changed
- [frontend] Accounts & Integrations tab scoped to active portfolio (Spec 2 prerequisite)
- [backend] `UserSettingsRead` / `UserSettingsUpdate` schemas gain four new fields (3 chart display + `default_portfolio_id`)
- [backend] Scoped trades, metrics, timeseries, imports, accounts, executions, and cash-transactions under `/api/v1/portfolios/{portfolio_id}/...`; legacy unscoped endpoints now return HTTP 410.
- [frontend] All dashboard pages read `activePortfolioId` from global context; per-page `AccountFilter` state removed
- [frontend] Sidebar nav-items are context-specific; Playbooks/Tags moved to Library context
- [frontend] Sidebar cleaned of sign-out and standalone account-management links
- Note: Playbooks & Tags management moved to Global Library context (Spec 2) — no Settings tab

### Migration
- [db] Added portfolio migration that creates a default portfolio per existing user and links all existing accounts automatically.

## [0.24.0] - 2026-04-20

### Added
- [backend] Split-aware execution linking with FIFO aggregator to correctly track position costs across partial closes and splits.
- [backend] Automatic underlying symbol extraction from OCC strings for IBKR XML imports (options trades).
- [frontend] TradeChart improvements: cyan (buy) and orange (sell) markers for executions; synthetic candles to bridge data gaps in low-volume assets.
- [backend] New test modules for execution linking, FIFO aggregation, and OCC string parsing.
- [db] Migrations for `position_id` on executions, `user_rating` on trades, and optimized indexes for split-tracking.

### Fixed
- [backend] Proportional commission validation logic to allow zero commissions on free trades while maintaining strict upper bounds.
- [frontend] `ExecutionRow` column alignment and trade detail layout fixes for improved readability on mobile devices.

### Changed
- [infra] Stabilized 36 Playwright E2E tests by adding robust locators and retry logic for flaky network requests.

## [0.22.0] - 2026-04-19

### Added
- [backend] Structured audit logging middleware and audit event service with JSON output and sensitive-field filtering.
- [infra] Grafana audit dashboard definition and documentation for audit log fields and dashboard usage.

## [0.21.0] - 2026-04-18

### Added
- [backend] Email-based self-service password reset: `POST /auth/forgot-password` sends a reset link to the registered address; `POST /auth/reset-password` validates the single-use JWT and updates the password.
- [backend] SMTP configuration fields (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `SMTP_TLS`) and `password_reset_enabled` computed property on `Settings`; feature is off unless all SMTP fields are present.
- [backend] `create_password_reset_token` / `consume_password_reset_token` in `security.py`: 1-hour JWT with `pwreset` claim and replay protection via the existing `used_otts` table.
- [backend] `GET /auth/config` response now includes `password_reset_enabled` flag.
- [backend] Unit tests for password-reset token functions; integration tests for `POST /auth/forgot-password`, `POST /auth/reset-password`, and `GET /auth/config`.
- [frontend] `/forgot-password` page: email form that always shows a static success message after submission to prevent user enumeration.
- [frontend] `/reset-password` page: reads `?token=` from the URL, validates new + confirm password, and redirects to `/login?reset=success` on success.
- [frontend] Login page shows "Forgot password?" link below the password field only when `password_reset_enabled` is `true`.
- [frontend] Login page shows a green success banner when arriving from `/reset-password` via `?reset=success`.

## [0.20.0] - 2026-04-18

### Added
- [backend] Email-based self-service password reset: `POST /auth/forgot-password` sends a reset link to the registered address; `POST /auth/reset-password` validates the single-use JWT and updates the password.
- [backend] SMTP configuration fields (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `SMTP_TLS`) and `password_reset_enabled` computed property on `Settings`; feature is off unless all SMTP fields are present.
- [backend] `create_password_reset_token` / `consume_password_reset_token` in `security.py`: 1-hour JWT with `pwreset` claim and replay protection via the existing `used_otts` table.
- [backend] `GET /auth/config` response now includes `password_reset_enabled` flag.
- [frontend] `/forgot-password` page: email form that always shows a static success message after submission to prevent user enumeration.
- [frontend] `/reset-password` page: reads `?token=` from the URL, validates new + confirm password, and redirects to `/login?reset=success` on success.
- [frontend] Login page shows "Forgot password?" link below the password field only when `password_reset_enabled` is `true`.
- [frontend] Login page shows a green success banner when arriving from `/reset-password` via `?reset=success`.

## [0.19.0] - 2026-04-18

### Added
- [backend] `LOCAL_AUTH_DISABLED` config flag: set to `true` to hide the username/password login form in the UI. Requires at least one external provider (Google or OIDC) to be configured; ignored otherwise to prevent lockout.
- [backend] `GET /api/v1/auth/config` endpoint returns `local_auth_enabled` field so the frontend can conditionally render the login form.
- [frontend] Login page reads `local_auth_enabled` from the auth config API and hides the credentials form when local auth is disabled.

### Changed
- [infra] Replaced TimescaleDB with plain **PostgreSQL 18** across all environments (`docker-compose.yml`, `docker-compose.test.yml`, `k8s/database/statefulset.yaml`). The PG 18 image requires the data volume to be mounted at `/var/lib/postgresql` (not `/var/lib/postgresql/data`).
- [backend] Removed `CREATE EXTENSION timescaledb` and `create_hypertable` calls from Alembic migrations `0001` and `f91cc12066ce`. The schema is now fully compatible with plain PostgreSQL.

## [0.17.0] - 2026-04-18

### Fixed
- [backend] Reformatted 7 backend files with ruff and restored `type: ignore[import-untyped]` for `authlib` import in `auth.py` (CI uses `mypy --strict`, which requires the annotation).

## [0.16.0] - 2026-04-18

### Fixed
- [frontend] Resolved TypeScript build error in `TradeForm`: removed `.transform()` from the optional `currency` Zod field (caused output/input type mismatch with `zodResolver`) and moved `.toUpperCase()` into `onSubmit`.

## [0.15.0] - 2026-04-18

### Fixed
- [infra] Renamed workspace member in `uv.lock` from `tradejournal-backend` to `tradesensei-backend`, fixing Docker image builds that failed with `--frozen` after the app rename.

## [0.14.0] - 2026-04-18

### Added
- [backend] Introduced `simplified-execution-model`: `LogicalExecution` now tracks `origin` (`imported|manual|merged|split`), `deleted` (soft-delete flag), `user_modified`, and `parent_id` fields instead of the former `status` enum.
- [backend] Soft-delete for imported/merged/split executions: `DELETE /executions/{id}` returns 200 with body; manual executions are hard-deleted (204 No Content).
- [backend] `POST /executions/{id}/restore` endpoint: un-deletes a soft-deleted execution and re-aggregates the parent trade.
- [backend] `POST /executions/{id}/split` endpoint: splits one execution into two child executions with `origin='split'` and the original soft-deleted.
- [backend] `POST /imports/{account_id}/fresh-start` endpoint: deletes all executions and trades for an account within a single transaction, then re-imports from the provided file.
- [backend] `GET /trades/{id}/executions` and `GET /executions` support `?include_deleted=true` to show soft-deleted rows.
- [backend] `PATCH /broker-raw-transactions/{id}/suppress` endpoint to toggle the `suppressed` flag on raw transactions, preventing re-import.
- [backend] Configurable `statement_timeout` guard (default 60 s) on the fresh-start endpoint via `FRESH_START_TIMEOUT` env var.
- [backend] Alembic migration to drop the deprecated `has_conflict` column from the `trades` table.
- [backend] Alembic migration to add `deleted`, `user_modified`, `parent_id`, `origin` columns and supporting indexes to `logical_executions`.
- [frontend] `ExecutionStatusBadge` component derives its color from `origin` + `deleted` + `user_modified` (Imported=blue, Edited=amber, Manual=violet, Merged=orange, Split=cyan, Deleted=gray).
- [frontend] `ExecutionLegsTable` "Show deleted" toggle; deleted rows rendered at 50% opacity with a Restore button.
- [frontend] `SplitExecutionModal` for splitting a single execution into two, with qty/price/timestamp fields and a live preview.
- [frontend] Fresh Start section in the Import dialog, gated behind an explicit acknowledgement checkbox.
- [frontend] `useRestoreExecution`, `useSplitExecution`, and updated `useTradeExecutions` React Query hooks.

### Changed
- [backend] `_re_aggregate_trade` now filters to `deleted=False` executions only (Decision 5 of the spec).
- [backend] Merge-trades service uses `passive_deletes=True` on the `logical_executions` relationship and refreshes the ORM collection before deleting non-survivor trades, preventing FK-cascade data loss.
- [backend] `LogicalExecution` SQLAlchemy model uses `Enum(AssetClass/Direction, create_type=False)` to match the pre-existing PostgreSQL enum types.
- [frontend] Removed `has_conflict` badge from `TradeRow` and conflict count badge from the sidebar.
- [frontend] Removed `ConflictBanner` component from the trade detail page.
- [frontend] `ExecutionRow` uses `origin`/`deleted`/`user_modified` fields instead of deprecated `status`.

### Removed
- [backend] `has_conflict` field removed from `Trade` model, `TradeUpdate`/`TradeFilters` schemas, and all repository/API filter logic.
- [backend] `?has_conflict` query parameter removed from `GET /api/v1/trades`.
- [frontend] `useConflictTradeCount` hook removed from `useTrades.ts`.

### Fixed
- [backend] `merge_trades` service now correctly re-aggregates the survivor after reassigning executions by expiring the session-cached collections via `session.refresh` before deleting non-survivor trades.
- [backend] `delete_execution` for manual executions now cascade-deletes the parent trade when it has no remaining active executions.

### Renamed
- Application renamed from **Trade Journal** to **Trade Sensei** across the full stack: package names (`tradesensei-backend`), Docker/K8s resources, database name, API title, session cookie, frontend UI strings, CI/CD image tags, and all documentation.

## [0.10.0] - 2026-04-03

### Added
- [backend] Added `net_pnl` and `net_pnl_eur` fields to the `Trade` model and Pydantic schemas.
- [backend] Created an Alembic migration to calculate `net_pnl` for existing closed trades.
- [backend] Updated the trade aggregator to automatically calculate net P&L and net P&L EUR for closed trades.
- [frontend] Added `net_pnl` and `net_pnl_eur` to the `Trade` interface and aggregation hooks.
- [frontend] Redesigned the `PerformanceAnalysisDashboard` table with themed groupings: Overview, Profit & Loss, Win/Loss, and Averages.
- [frontend] Updated dashboard Insights and Charting to use Net P&L metrics as the primary performance indicator.

### Changed
- [frontend] Improved table visual hierarchy with theme-responsive borders (`#dadbdf` in light, `#29292b` in dark).

## [0.7.0] - 2026-03-28

### Fixed
- [frontend] Fixed Account E2E tests by adding `page.reload()` and count-based assertions for reliable deletion verification.
- [frontend] Stabilized `playwright.config.ts` by fixing `baseURL` and ensuring correct `storageState` inheritance across test projects.
- [frontend] Improved account deletion hook to correctly invalidate `trades` and `stats` caches, ensuring UI consistency.
- [auth] Made frontend redirect URLs configurable for OIDC/OAuth to support diverse deployment environments.

### Changed
- [infra] Updated `ci-green-loop` skill to support local verification via `gh act` before pushing.

## [0.6.0] - 2026-03-28

### Added
- [backend] Added generic OIDC client support via Authlib with configuration through environment variables.
- [backend] Implemented OIDC login, callback, and token exchange endpoints.
- [backend] Added session middleware to FastAPI for OAuth state management.
- [frontend] Added OIDC sign-in button and dynamic auth configuration.
- [frontend] Switched all API calls to relative paths (`/api/proxy`) for better Docker and Kubernetes compatibility.

### Fixed
- [frontend] Updated `OAuthErrorBanner` to be provider-agnostic.
- [frontend] Fixed Next.js proxy to handle OAuth redirects manually by setting `redirect: "manual"`.
- [backend] Forced `email_verified = True` for OIDC to support internal providers like Authentik.

### Changed
- [infra] Renamed `INTERNAL_API_URL` to `API_URL` and removed obsolete `NEXT_PUBLIC_API_URL`, `NEXTAUTH_SECRET`, and `NEXTAUTH_URL` from frontend service.

### Added
- [frontend] Added a collapsible desktop sidebar with drawer mode, persistent state in localStorage, and a floating toggle button for a cleaner workspace. Keyboard shortcut `Cmd/Ctrl + B` toggles the sidebar.

### Fixed
- [frontend] Playbook creation now shows immediately in the list without requiring a second item to be created (optimistic update via `setQueryData`).
- [frontend] Tag creation now shows immediately in the list without requiring a second item to be created (optimistic update via `setQueryData`).
- [frontend] Playbook update and delete now reflect immediately in the UI without requiring a page refresh (optimistic cache update via `setQueryData`).
- [frontend] Tag delete now reflects immediately in the UI without requiring a page refresh (optimistic cache update via `setQueryData`).
- [frontend] Tag filtering in the trades overview now works correctly — uses OR logic so trades with any of the selected tags are returned.
- [frontend] Account filter in the trades overview is now visible for all users, not just those with multiple accounts.
- [backend] Fixed tag filter in `GET /api/v1/trades` — FastAPI's `Depends()` does not parse `list[UUID]` query parameters from Pydantic models; `tag_ids` is now declared as an explicit `Query()` parameter on the endpoint and merged into the filter object before the service call.
- [backend] Fixed 500 Internal Server Error on `/api/v1/metrics/summary` and `/api/v1/metrics/equity-curve` caused by `MissingGreenlet` error in async SQLAlchemy when Pydantic serialized unloaded relationships (`playbook`, `tags`, `trade_notes`). All required relationships are now eagerly loaded via `selectinload`.

## [0.5.1] - 2026-03-26

### Added
- [infra] Implemented the `bump-version` skill and automated versioning tool for cross-component version synchronization.

### Changed
- [infra] Updated `package.json` files and component versions to follow the `0.5.x` semantic versioning scheme.

## [0.5.0] - 2026-03-26

### Added

- [frontend] "View Report" buttons added to the `PerformanceAnalysisDashboard` table to improve E2E test stability and user navigation.
- [backend] Google OAuth 2.0 integration: `users` table fields, `AuthService` logic, and API endpoints for authorization, callback, and token exchange.
- [frontend] Google Sign-In support: brand-compliant button, OAuth error handling, and session callback processing.
- [backend] Playbook, Tagging, and Psychological Note models with full CRUD API support.
- [backend] Time-series aggregation endpoints for P&L (daily/monthly), asset classes, symbols, and return distribution.
- [frontend] Initial dashboard visualization: metrics cards, equity curve, and drawdown charts using Recharts.
- [frontend] Advanced trade management: paginated trade list and broker import (IBKR/Schwab) UI.
- [infra] Iterative CI recovery skill (`ci-green-loop`) for automated triage and fix of GitHub Actions failures.

### Fixed

- [frontend] Performance Reports E2E tests (`reports.spec.ts`) now correctly locate and interact with the "View Report" buttons.

## [0.4.0] - 2026-03-15

### Added

- [backend] IBKR Activity Statement CSV parser and Charles Schwab trade history parser.
- [backend] Multi-part file upload endpoint for broker imports with ownership validation.

## [0.3.0] - 2026-03-01

### Added

- [backend] Performance metrics engine: win rate, profit factor, expectancy, Sharpe ratio, and max drawdown.
- [backend] Equity curve and drawdown curve time-series generation.

## [0.2.0] - 2026-02-15

### Added

- [backend] Multi-user support with User and Account models.
- [backend] JWT-based authentication with refresh token rotation and revocation.
- [backend] Account CRUD with strict user-level data isolation.

## [0.1.0] - 2026-02-01

### Added

- [backend] Initial data model and REST API for Trade management.
- [backend] TimescaleDB integration with hypertable partitioning for trades.
- [infra] Dockerized development stack and GitHub Actions CI/CD pipelines.


[1.24.0]: https://github.com/framatsch/TradeSensei/compare/v1.23.0...v1.24.0
[1.23.0]: https://github.com/framatsch/TradeSensei/compare/v1.22.0...v1.23.0
[1.22.0]: https://github.com/framatsch/TradeSensei/compare/v1.21.0...v1.22.0
[1.21.0]: https://github.com/framatsch/TradeSensei/compare/v1.20.0...v1.21.0
[1.20.0]: https://github.com/framatsch/TradeSensei/compare/v1.19.3...v1.20.0
[1.19.3]: https://github.com/framatsch/TradeSensei/compare/v1.19.2...v1.19.3
[1.19.2]: https://github.com/framatsch/TradeSensei/compare/v1.19.1...v1.19.2
[1.19.1]: https://github.com/framatsch/TradeSensei/compare/v1.19.0...v1.19.1
[1.19.0]: https://github.com/framatsch/TradeSensei/compare/v1.18.1...v1.19.0
[1.18.1]: https://github.com/framatsch/TradeSensei/compare/v1.18.0...v1.18.1
[1.18.0]: https://github.com/framatsch/TradeSensei/compare/v1.17.0...v1.18.0
[1.17.0]: https://github.com/framatsch/TradeSensei/compare/v1.16.5...v1.17.0
[1.16.5]: https://github.com/framatsch/TradeSensei/compare/v1.16.4...v1.16.5
[1.16.4]: https://github.com/framatsch/TradeSensei/compare/v1.16.3...v1.16.4
[1.16.3]: https://github.com/framatsch/TradeSensei/compare/v1.16.2...v1.16.3
[1.16.2]: https://github.com/framatsch/TradeSensei/compare/v1.16.1...v1.16.2
[1.16.1]: https://github.com/framatsch/TradeSensei/compare/v1.16.0...v1.16.1
[1.16.0]: https://github.com/framatsch/TradeSensei/compare/v1.15.0...v1.16.0
[1.15.0]: https://github.com/framatsch/TradeSensei/compare/v1.14.0...v1.15.0
[1.14.0]: https://github.com/framatsch/TradeSensei/compare/v1.13.0...v1.14.0
[unreleased]: https://github.com/framatsch/TradeSensei/compare/v1.31.0...HEAD
[1.31.0]: https://github.com/framatsch/TradeSensei/compare/v1.30.0...v1.31.0
[1.30.0]: https://github.com/framatsch/TradeSensei/compare/v1.29.2...v1.30.0
[1.29.2]: https://github.com/framatsch/TradeSensei/compare/v1.29.1...v1.29.2
[1.29.1]: https://github.com/framatsch/TradeSensei/compare/v1.29.0...v1.29.1
[1.29.0]: https://github.com/framatsch/TradeSensei/compare/v1.28.1...v1.29.0
[1.28.1]: https://github.com/framatsch/TradeSensei/compare/v1.28.0...v1.28.1
[1.28.0]: https://github.com/framatsch/TradeSensei/compare/v1.27.2...v1.28.0
[1.27.2]: https://github.com/framatsch/TradeSensei/compare/v1.27.1...v1.27.2
[1.27.1]: https://github.com/framatsch/TradeSensei/compare/v1.27.0...v1.27.1
[1.27.0]: https://github.com/framatsch/TradeSensei/compare/v1.26.1...v1.27.0
[1.26.1]: https://github.com/framatsch/TradeSensei/compare/v1.26.0...v1.26.1
[1.26.0]: https://github.com/framatsch/TradeSensei/compare/v1.25.0...v1.26.0
[1.25.0]: https://github.com/framatsch/TradeSensei/compare/v1.24.0...v1.25.0
[1.13.0]: https://github.com/framatsch/TradeSensei/compare/v1.12.0...v1.13.0
[1.12.0]: https://github.com/framatsch/TradeSensei/compare/v1.11.0...v1.12.0
[1.11.0]: https://github.com/framatsch/TradeSensei/compare/v1.10.0...v1.11.0
[1.10.0]: https://github.com/framatsch/TradeSensei/compare/v1.9.1...v1.10.0
[1.9.1]: https://github.com/framatsch/TradeSensei/compare/v1.9.0...v1.9.1
[1.9.0]: https://github.com/framatsch/TradeSensei/compare/v1.8.3...v1.9.0
[1.8.3]: https://github.com/framatsch/TradeSensei/compare/v1.8.2...v1.8.3
[1.8.2]: https://github.com/framatsch/TradeSensei/compare/v1.8.1...v1.8.2
[1.8.1]: https://github.com/framatsch/TradeSensei/compare/v1.8.0...v1.8.1
[1.8.0]: https://github.com/framatsch/TradeSensei/compare/v1.7.0...v1.8.0
[1.7.0]: https://github.com/framatsch/TradeSensei/compare/v1.6.1...v1.7.0
[1.6.1]: https://github.com/framatsch/TradeSensei/compare/v1.6.0...v1.6.1
[1.6.0]: https://github.com/framatsch/TradeSensei/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/framatsch/TradeSensei/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/framatsch/TradeSensei/compare/v1.3.6...v1.4.0
[1.3.6]: https://github.com/framatsch/TradeSensei/compare/v1.3.5...v1.3.6
[1.3.5]: https://github.com/framatsch/TradeSensei/compare/v1.3.4...v1.3.5
[1.3.4]: https://github.com/framatsch/TradeSensei/compare/v1.3.3...v1.3.4
[1.3.3]: https://github.com/framatsch/TradeSensei/compare/v1.3.2...v1.3.3
[1.3.2]: https://github.com/framatsch/TradeSensei/compare/v1.3.1...v1.3.2
[1.3.1]: https://github.com/framatsch/TradeSensei/compare/v1.3.0...v1.3.1
[1.3.0]: https://github.com/framatsch/TradeSensei/compare/v1.2.5...v1.3.0
[1.2.5]: https://github.com/framatsch/TradeSensei/compare/v1.2.4...v1.2.5
[1.2.4]: https://github.com/framatsch/TradeSensei/compare/v1.2.3...v1.2.4
[1.2.3]: https://github.com/framatsch/TradeSensei/compare/v1.2.2...v1.2.3
[1.2.2]: https://github.com/framatsch/TradeSensei/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/framatsch/TradeSensei/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/framatsch/TradeSensei/compare/v1.1.2...v1.2.0
[1.1.2]: https://github.com/framatsch/TradeSensei/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/framatsch/TradeSensei/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/framatsch/TradeSensei/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/framatsch/TradeSensei/compare/v0.27.1...v1.0.0
[0.27.1]: https://github.com/framatsch/OpenTradeJournal/compare/v0.27.0...v0.27.1
[0.27.0]: https://github.com/framatsch/TradeSensei/compare/v0.26.2...v0.27.0
[0.24.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.22.0...v0.24.0
[0.22.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.21.0...v0.22.0
[0.17.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.13.0...v0.14.0
[0.7.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/framatsch/OpenTradeJournal/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/framatsch/OpenTradeJournal/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/framatsch/OpenTradeJournal/releases/tag/v0.1.0
