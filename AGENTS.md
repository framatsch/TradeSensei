# AGENTS.md — Trade Sensei Platform

Primary context file — read this before writing any code or making decisions.

---

## 0. Engineering Rules

These apply to every task, every agent, every change.

### Think Before Coding
Don't assume. Don't hide confusion. Surface tradeoffs.

- State assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them — don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

### Simplicity First
Minimum code that solves the problem. Nothing speculative.

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

### Surgical Changes
Touch only what you must. Clean up only your own mess.

- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- Remove imports/variables/functions that **your changes** made unused — not pre-existing dead code.
- If you notice unrelated dead code, mention it — don't delete it.

### Goal-Driven Execution
Define success criteria. Loop until verified.

- Transform tasks into verifiable goals: "Add validation" → "Write tests for invalid inputs, then make them pass."
- For multi-step tasks, state a brief plan with per-step verification before starting.
- Strong success criteria let you loop independently. Weak criteria require constant clarification.

---

## 1. Project Goal

**Trade Sensei Platform** — statistical analysis and visualization of trading data.

Core features: trade journaling, performance metrics (win rate, profit factor, Sharpe ratio, drawdown), playbook system, psychological tagging, equity-curve visualization.

---

## 2. Technology Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.12+, FastAPI (async), Pydantic v2, SQLAlchemy 2.0 async, Alembic |
| Database | TimescaleDB (PostgreSQL extension) |
| Frontend | Next.js 14 App Router, TypeScript strict, Tailwind CSS, Recharts, TanStack Query |
| API Client | OpenAPI-generated (`openapi-ts`) — never write raw `fetch()` to the backend |
| Package mgmt | `uv` (backend), `npm` (frontend) |
| Infrastructure | Docker + Docker Compose (Alpine), GitHub Actions CI, Nginx (prod) |

---

## 3. Architecture Principles

- **API-First** — backend is a standalone REST API; frontend and backend are fully decoupled.
- **Layered** — no business logic in route handlers; no DB queries in service classes.
- **Async by Default** — all DB operations and external calls are async.
- **Immutable DTOs** — Pydantic schemas for request/response; ORM models are never exposed directly.
- **Fail-Fast Validation** — validation happens at the API boundary (Pydantic), not deep inside logic.

---

## 4. Layer Model (Backend)

```
app/
├── api/          # Route handlers (FastAPI Router) — HTTP logic only
├── services/     # Business logic — orchestrates repositories
├── repositories/ # Data access — SQLAlchemy queries only
├── models/       # SQLAlchemy ORM models (DB tables)
├── schemas/      # Pydantic schemas (DTOs for request/response)
├── core/         # Config, DB session, dependencies
└── utils/        # Pure helper functions (no dependencies)
```

Detailed rules (anti-patterns, standards, DB conventions) live in the relevant agent files — see §6 below.

---

## 5. Non-Negotiable Rules

- **Language** — all code, comments, and commit messages in English.
- **Types** — `mypy --strict` must pass with zero errors.
- **Money** — use `Decimal` for all monetary values, never `float`.
- **Time** — all timestamps are timezone-aware UTC.
- **DB** — schema changes via Alembic only; never `create_all()` in production.
- **Packages** — `uv add` only; never `pip install` or edit `pyproject.toml` manually.
- **Frontend** — no `dark:` modifiers; use semantic tokens (`bg-background`, `text-foreground`, …).
- **UI & Design** — every visual change follows **`docs/DESIGN.md`**. See "UI & Design System" below.
- **OpenSpec** — before implementing any OpenSpec task, run `/openspec-apply-change` first.
- **Broker ingestion** — every path must terminate in `ImportService.import_trades()`. See below.
- **MCP tools** — every tool in the registry names its permission (`app/core/token_permissions.py`). The account limit of a token is a session filter (`app/core/account_limit.py`), never a condition per tool. Lift it only after checking every given id with it.

### UI & Design System — `docs/DESIGN.md` (MANDATORY for all UI work)

> [!IMPORTANT]
> **`docs/DESIGN.md` is the single source of truth for look & feel** (colors, tokens,
> opaque tonal surfaces, typography, radii, interaction states). Read it before touching any
> file under `frontend/`. `docs/styleguide.md` explains *how* the tokens are wired into
> Tailwind / `globals.css`; if the two disagree, `docs/DESIGN.md` wins.

Core rules (full spec in `docs/DESIGN.md` v2.0 — Performance-First Zero-Blur UI System):
- **Dual-Theme Zero-Blur Architecture** — *Layered Anthracite* (`.dark` default,
  `--bg-canvas: #11141B`, `--bg-panel: #191E28`, `--bg-sub: #222936` — no pure black) and
  *Pure White* (`:root` light, `--bg-canvas: #F8F9FB`, `--bg-panel: #FFFFFF`,
  `--bg-sub: #F3F5F9`). All surfaces are 100 % opaque; depth comes only from the three
  tonal levels and `1px` hairline borders. Colors come only from the CSS custom properties in
  `frontend/app/globals.css` via semantic Tailwind tokens. Never hardcode hex, never use `dark:`.
- **Zero generic SaaS blue** — `blue-*`, `indigo-*`, `sky-*` (and `violet-*`, `purple-*`,
  `cyan-*` as accent substitutes, plus butter-yellow `#FEF3C7` / `amber-100`) are forbidden
  in classes, inline styles and chart colors. Exception: user-chosen tag/taxonomy colors
  (`lib/constants/colors.ts`) are user data.
- **UI Selection vs. Market Status Signals** — Solid Amber CTAs (`--cta-bg`: `#D97706`
  Light / `#F59E0B` Dark, `.btn-primary` with dark `--cta-text`), Soft-Orange selection
  (`--sel-bg`: `#FFF4ED` Light / `rgba(245, 158, 11, 0.14)` Dark) and `--amber` focus rings /
  `2px` selection edges. Market/P&L state uses only `success`/`danger`/`warning`
  (`--emerald`/`--rose`/`--caution-*`). Caution is always rendered with a `1px dashed`
  border so it never collides with solid amber selection.
- **Numbers** — every price, P&L, percentage, count and timestamp uses `font-mono`
  (IBM Plex Mono) with `tabular-nums` (`.tnum`).
- **Zero-Blur · 60 FPS (CRITICAL)** — **No** `backdrop-filter`, `backdrop-blur-*`,
  `backdrop-saturate-*`, `filter: blur()` / `saturate()`, ambient orbs, glass classes or
  `transition-all` anywhere. Shared opaque utilities: `.surface-chrome`, `.solid-card`,
  `.panel-sub`, `.panel-float`, `.btn-primary`, `.btn-secondary`, `.btn-ghost`, `.wl-row`,
  `.radiant-table`. Guarded by `frontend/__tests__/app/zero-blur-guard.test.ts` and
  `frontend/__tests__/app/globals-theme-parity.test.ts`.

Rollout status: `openspec/changes/apply-design-system/` (styling-only migration of the
existing UI to `docs/DESIGN.md` v2.0).

### Broker Ingestion Paths

**There is exactly one import pipeline.** Every path by which broker data enters the
system — manual file upload, scheduled account sync, direct broker API pull — MUST
terminate in `ImportService.import_trades()`.

Rules
- A broker-specific client MAY fetch a payload from a remote API.
- That client MUST NOT parse, aggregate, deduplicate, or persist trade data.
- No ingestion path may call `TradeRepository.create()` directly. Manual user-driven
  creation (`TradeService.create_trade`, `partial_close_trade`) is the only exception.
- Pass the fetched payload through unchanged. Do not introduce a broker-specific
  intermediate representation — that becomes a third format to keep in sync.

Broker adapter contract (`backend/app/services/brokers/`)
- Each broker is exactly one `BrokerAdapter` (`contracts.py`) registered in
  `registry.py`: a `BrokerType` key, the `AccountType` it serves, an `ImportPolicy`,
  and optional capability slots — `file_import`, `account_binding`, `remote_sync`,
  `connection`. A `None` slot means "not supported" and is rejected at the call site.
- Registered adapters: `IBKR_ADAPTER`, `SCHWAB_ADAPTER`, `GENERIC_ADAPTER` and
  `SNAPTRADE_ADAPTER` (`registry.py`). The `snaptrade` adapter reads one SnapTrade
  sub-account per TradeSensei account with a user-owned Personal key (no
  `userId`/`userSecret`); signing and paging live in `app/utils/snaptrade_client.py`,
  parsing in `app/utils/parsers/snaptrade_json.py`, linking in
  `SnapTradeLinkService`. Credentials and link data are encrypted
  `AccountProperty` rows (no new columns). `snaptrade_consumer_key` is a
  **write-only** property (`WRITE_ONLY_PROPERTY_KEYS`): never returned by
  `GET .../credentials` (reported via `stored_write_only_keys`) and ignored when
  blank on PATCH. Link/internal keys (`snaptrade_account_id`,
  `snaptrade_authorization_id`, `snaptrade_institution_name`,
  `snaptrade_bound_account_id`) are written only by the link endpoint. Setup:
  `docs/snaptrade-setup.md`.
  The `generic` adapter serves `AccountType.GENERIC` ("Other
  broker") with file import (`json`, `csv`) only — no sync, connection or account
  binding — and validates the Trade Sensei Execution Format v1 defined in
  `app/schemas/generic_import.py`. Generic splits are insert-only and each
  account's ID strategy (`external_id` or `fingerprint`) is locked on first
  import; see `docs/import-generic-format.md`.
- `ImportService.import_trades()` consumes only the adapter's `CanonicalImportBatch`
  (executions as `BrokerRawTransactionCreate`, corporate actions, warnings) and must
  never branch on a broker — enforced by `tests/unit/test_import_service_broker_agnostic.py`.
  Broker-specific behavior goes into a capability or an `ImportPolicy` flag.
- Combo grouping, net cash and position flips read the broker-neutral
  `broker_raw_transactions.order_id` / `net_cash` / `is_mixed_execution` columns,
  never broker keys in `raw_data`.
- `BrokerService.sync_account` resolves the adapter, lets `remote_sync.fetch()` return
  the unchanged payload, then calls `ImportService.import_trades()` with the adapter key.
  Reference: `IBKRRemoteSync` / `SchwabRemoteSync`.
- **Scheduled sync:** `BrokerAdapter.supports_scheduled_sync` defaults to `False` (`True`
  for `ibkr`, `schwab` and `snaptrade`; `False` for `generic`). An in-process loop in
  `app/services/scheduled_sync.py` (started in `app/main.py` lifespan) polls every 60 s,
  sets `app.current_user_id` per transaction for RLS, claims `(account_id, slot_date)` in
  `broker_import_runs` (committed separately from the import), runs due accounts
  sequentially via `BrokerService.sync_account()` with `overwrite_manually_edited=False`
  and a 10-minute timeout, and stores credential-redacted errors. `ImportService.import_trades()`
  and `fresh_start_import()` serialize concurrent imports per account via
  `AccountRepository.lock_by_id()`. All metadata writers (including MCP `sync_trade_metadata`,
  bulk tagging, tag-only updates and open-position metadata propagation) set
  `is_manually_edited=True`.
- Pure parsing stays in `app/utils/parsers/` (no DB, no HTTP); adapters live in
  `services/` because binding, sync and auth need the session or HTTP.

How to add a broker
1. Add a parser in `app/utils/parsers/` whose `parse_raw()` returns
   `BrokerRawTransactionCreate` rows with `order_id`, `net_cash` and
   `is_mixed_execution` populated (or explicitly `None`/`False`).
2. Add `app/services/brokers/<broker>/adapter.py` with the capabilities the broker
   supports and a `BrokerAdapter` constant; add the key to `BrokerType` and the
   adapter to `_ADAPTERS` in `registry.py` (plus the `AccountType` value).
3. Do not touch `ImportService`, `BrokerService` or the upload route — extensions,
   sync and connection-test dispatch come from the registry.
4. Add fixtures under `backend/tests/fixtures/<broker>/` and golden-master cases in
   `tests/integration/test_import_golden_master.py`.

Golden master
- `tests/integration/test_import_golden_master.py` snapshots the persisted import state
  for every fixture and ingestion path. A diff is a behavior change to investigate,
  not to re-snapshot; regenerate deliberately with `UPDATE_GOLDEN=1`.

Why this rule exists
- A parallel ingestion implementation silently misses every protection, invariant,
  and bug fix applied to the primary path. `FlexImportService` did exactly that: it
  used the legacy `parse()` instead of `parse_raw()`, created no `LogicalExecution`
  rows at all, and had no knowledge of protected-trade isolation. The result was
  leg-less phantom trades in production while the primary path was demonstrably
  correct. See `openspec/changes/unified-ibkr-import-pipeline/design.md`.
- What you inherit for free by delegating: the raw-transaction layer, logical
  executions with trade links, protected-trade isolation, orphan-lot suppression,
  anchor-based trade identity, the zero-insert guard, split-aware execution linking,
  combo position building, and protection reporting in `ImportResult`.

### Audit Logging Policy

All backend changes must follow the audit logging policy. Audit logs are emitted by
middleware for standard CRUD endpoints, while complex operations require manual
audit events with safe metadata only.

Coverage
- POST/PUT/PATCH/DELETE endpoints are automatically logged by middleware.
- GET requests are logged only when `LOG_LEVEL=DEBUG`.
- Manual audit events are required for complex operations (bulk actions, imports,
  merges, restores) when you need to log additional metadata such as counts.

Sensitive data exclusion
- Never log: P&L, commissions, prices, quantities, strategy notes, playbook names,
  tag names, passwords, tokens, API secrets.
- Log only safe identifiers (user_id, resource_id) and hashed email (`email_hash`).

Action naming
- Use `<resource>.<verb>` format (e.g., `trade.created`, `account.deleted`).
- Standard verbs: created, updated, deleted, merged, split, restored, completed,
  failed.

Error logging
- Wrap critical operations in try/except where needed and log with `logger.error()`.
- Log validation failures with field names and error messages (no sensitive values).

Examples
- Middleware auto-logging: `backend/app/core/audit_middleware.py`
- Manual audit event pattern: `backend/app/services/audit_service.py`
- Error logging pattern: `backend/app/core/audit_middleware.py`

Agent instructions
- backend-engineer: verify audit logging coverage for new endpoints; add manual
  audit events for complex operations.
- frontend-engineer: confirm backend endpoints have audit logging (middleware or
  manual) and document expected actions in PRs.
- code-reviewer: check audit coverage, sensitive data exclusion, error logging,
  and action naming conventions.

---

## 6. Iteration Status

| Iteration | Focus | Status |
|-----------|-------|--------|
| 1 | Data model, Pydantic schemas, base API + DB | Complete |
| 2 | User model, Account model, JWT auth (multi-user) | Complete |
| 3 | Performance metrics, statistical aggregation | Complete |
| 4 | Broker import: IBKR + Schwab (file upload + parser) | Complete |
| 5 | Time-series endpoints, initial frontend | Complete |
| 6 | Playbook, tagging, psychological notes | Complete |
| 7 | Simplified execution model (origin/deleted/restore) | Complete |
| 8 | Live broker API connections (IBKR TWS, Schwab API) | Stretch |
| 9 | Portfolio core data model, scoped APIs, and app-state navigation (Frontend) | Complete |

---

## 7. Reference Docs

| Topic | Location |
|-------|---------|
| **UI design system (look & feel, tokens) — mandatory for UI work** | **`docs/DESIGN.md`** |
| Frontend token wiring / utility classes | `docs/styleguide.md` |
| API usage notes | `docs/api-usage.md` |
| Environment variables | `docs/dev-guide.md` |
| CI/CD pipelines | `.github/workflows/` |
| DB migration workflow | `.opencode/skills/db-migration/SKILL.md` |
| Local dev setup | `docs/dev-guide.md` |
| Execution overwrite protection spec | `openspec/specs/execution-overwrite-protection/spec.md` |

---

## 8. Agent Strategy

Custom subagents are defined in `.opencode/agents/`. The primary `build` agent
invokes them via the Task tool. Subagents can also be called manually with `@<name>`.

### Available Subagents

| Agent | File | Responsibility |
|-------|------|----------------|
| `backend-engineer` | `.opencode/agents/backend-engineer.md` | Python/FastAPI implementation following the layered architecture |
| `frontend-engineer` | `.opencode/agents/frontend-engineer.md` | Next.js/TypeScript implementation, Tailwind, Recharts |
| `test-writer` | `.opencode/agents/test-writer.md` | pytest (backend) and React Testing Library (frontend) tests |
| `openapi-docs` | `.opencode/agents/openapi-docs.md` | FastAPI route annotations and Pydantic field descriptions |
| `code-reviewer` | `.opencode/agents/code-reviewer.md` | Architecture compliance, type safety, security — read-only |
| `docs-writer` | `.opencode/agents/docs-writer.md` | AGENTS.md, user guide, API usage examples, dev setup guide |
| `changelog-writer` | `.opencode/agents/changelog-writer.md` | CHANGELOG.md maintenance (Keep a Changelog format) |
| `ui-reviewer` | `.opencode/agents/ui-reviewer.md` | Visual review of frontend screenshots — layout, a11y, design system |
| `deployment-diagnoser` | `.opencode/agents/deployment-diagnoser.md` | Kubernetes + Playwright diagnostics and deployment fixes |

### Available Skills

Skills are invokable workflows stored in `.opencode/skills/<name>/SKILL.md`.

| Skill | Directory | Description |
|-------|-----------|-------------|
| `commit-helper` | `.opencode/skills/commit-helper/` | Conventional commit message generation via `tools/commit_helper.py` |
| `safe-commit` | `.opencode/skills/safe-commit/` | Orchestrates backend checks (lint, typecheck, tests, migrations) before using commit-helper |
| `lint-check` | `.opencode/skills/lint-check/` | Run ruff check, ruff format, and mypy --strict via `tools/lint_check.py` |
| `unit-test` | `.opencode/skills/unit-test/` | Run pytest with coverage via `tools/unit_test.py` |
| `db-migration` | `.opencode/skills/db-migration/` | Full Alembic migration workflow including TimescaleDB hypertable steps |
| `openapi-sync` | `.opencode/skills/openapi-sync/` | Regenerate the frontend OpenAPI client from the live FastAPI spec |
| `deploy-local` | `.opencode/skills/deploy-local/` | Docker Compose start/stop/reset/debug workflow for local development |
| `docker-build` | `.opencode/skills/docker-build/` | Local and multi-arch Docker image build workflow |
| `ci-green-loop` | `.opencode/skills/ci-green-loop/` | Iterative GitHub Actions triage and fix loop until CI is fully green |
| `ui-visual-check` | `.opencode/skills/ui-visual-check/` | Screenshot-based visual review using the `ui-reviewer` subagent |
| `ocr` | `.opencode/skills/ocr/` | AI-powered multi-agent code review and PR analysis |

### Standard Task Flow

For every feature that touches both backend and frontend:

```
1. backend-engineer + frontend-engineer   (parallel)
2. test-writer                            (after both complete)
3. openapi-docs                           (parallel with test-writer, after backend)
4. code-reviewer                          (after all implementation is done)
5. ui-reviewer                            (frontend changes only — after code-reviewer)
6. docs-writer                            (update AGENTS.md + api-usage.md)
7. changelog-writer                       (append to [Unreleased] section)
```

For backend-only changes: skip steps 1 `frontend-engineer`, 3 `openapi-docs`, and 5 `ui-reviewer`.
For frontend-only changes: skip step 1 `backend-engineer` and step 3 `openapi-docs`.

---

> **Maintenance note — OCR managed block:** `ocr init` appends the `<!-- OCR:START/END -->` block wherever it runs. In **CLAUDE.md** the block must stay at the **top** (Claude Code loads it fully, but editors should not push it down as the file grows). In **AGENTS.md** the block is intentionally at the bottom because agents are always told to read this file explicitly — truncation is not a risk. If CLAUDE.md ever exceeds ~200 lines and context loading becomes a concern, keep the OCR block as the first section.

*Last updated: Iteration 7 — Consolidated context; engineering rules added; details delegated to agent/skill files*



<!-- headroom:rtk-instructions -->
# RTK (Rust Token Killer) - Token-Optimized Commands

When running shell commands, **always prefix with `rtk`**. This reduces context
usage by 60-90% with zero behavior change. If rtk has no filter for a command,
it passes through unchanged — so it is always safe to use.

## Key Commands
```bash
# Git (59-80% savings)
rtk git status          rtk git diff            rtk git log

# Files & Search (60-75% savings)
rtk ls <path>           rtk read <file>         rtk grep <pattern>
rtk find <pattern>      rtk diff <file>

# Test (90-99% savings) — shows failures only
rtk pytest tests/       rtk cargo test          rtk test <cmd>

# Build & Lint (80-90% savings) — shows errors only
rtk tsc                 rtk lint                rtk cargo build
rtk prettier --check    rtk mypy                rtk ruff check

# Analysis (70-90% savings)
rtk err <cmd>           rtk log <file>          rtk json <file>
rtk summary <cmd>       rtk deps                rtk env

# GitHub (26-87% savings)
rtk gh pr view <n>      rtk gh run list         rtk gh issue list

# Infrastructure (85% savings)
rtk docker ps           rtk kubectl get         rtk docker logs <c>

# Package managers (70-90% savings)
rtk pip list            rtk pnpm install        rtk npm run <script>
```

## Rules
- In command chains, prefix each segment: `rtk git add . && rtk git commit -m "msg"`
- For debugging, use raw command without rtk prefix
- `rtk proxy <cmd>` runs command without filtering but tracks usage
<!-- /headroom:rtk-instructions -->

<!-- OCR:START -->
## Open Code Review Instructions

These instructions are for AI assistants handling code review in this project.

Always open `.ocr/skills/SKILL.md` when the request:
- Asks for code review, PR review, or feedback on changes
- Mentions "review my code" or similar phrases
- Wants multi-perspective analysis of code quality
- Asks to map, organize, or navigate a large changeset

Use `.ocr/skills/SKILL.md` to learn:
- How to run the 8-phase review workflow
- How to generate a Code Review Map for large changesets
- Available reviewer personas and their focus areas
- Session management and output format

Keep this managed block so `ocr init` can refresh the instructions.
<!-- OCR:END -->
