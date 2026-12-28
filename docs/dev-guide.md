# Developer guide

This guide covers everything you need to get the Trade Sensei backend
running locally, run the test suite, and add new features.

---

## Prerequisites

| Tool | Minimum version | Install |
|------|----------------|---------|
| Python | 3.12 | [python.org](https://www.python.org/downloads/) |
| uv | latest | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Docker | 24+ | [docs.docker.com](https://docs.docker.com/engine/install/) |
| Docker Compose | v2 (bundled with Docker Desktop) | — |

All Python dependency management uses `uv` exclusively. Do not use `pip` or
`poetry` in this project.

---

## Quick start

```bash
# 1. Clone the repository
git clone https://github.com/<org>/tradesensei.git
cd tradesensei

# 2. Start the database
docker compose up -d db

# 3. Move into the backend directory and install dependencies
cd backend
uv sync

# 4. Copy the example env file and fill in your values
cp .env.example .env   # or create .env manually — see section below

# 5. Apply migrations
uv run alembic upgrade head

# 6. Start the API server with hot-reload
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

The API is now live at `http://localhost:8000`.
Interactive docs are available at `http://localhost:8000/docs`.

---

## Environment variables

All configuration is loaded from environment variables. Create a `.env` file
in `backend/` (it is gitignored) or export them in your shell.

| Variable | Type | Default | Required | Description |
|---|---|---|---|---|
| `DATABASE_URL` | `str` | — | Yes | Async SQLAlchemy URL: `postgresql+asyncpg://user:pass@host:5432/dbname` |
| `SECRET_KEY` | `str` | — | Yes | Random 256-bit key for JWT signing (used from Iteration 2) |
| `ENVIRONMENT` | `str` | `development` | No | Runtime mode — `development` or `production` |
| `LOG_LEVEL` | `str` | `INFO` | No | Python logging level: `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `CORS_ORIGINS` | `list[str]` | `["http://localhost:3000"]` | No | Comma-separated list of allowed CORS origins |
| `GOOGLE_CLIENT_ID` | `str` | — | No | OAuth 2.0 client ID from Google Cloud Console; required to enable Google login |
| `GOOGLE_CLIENT_SECRET` | `str` | — | No | OAuth 2.0 client secret from Google Cloud Console; required to enable Google login |
| `GOOGLE_REDIRECT_URI` | `str` | — | No | Redirect URI registered in Google Cloud Console (e.g. `http://localhost:8000/api/v1/auth/google/callback`) |
| `SMTP_HOST` | `str` | — | No | SMTP server hostname (e.g. `smtp.gmail.com`); required to enable password reset |
| `SMTP_PORT` | `int` | `587` | No | SMTP server port. Defaults to 587 (STARTTLS). |
| `SMTP_USER` | `str` | — | No | SMTP authentication username; required to enable password reset |
| `SMTP_PASSWORD` | `str` | — | No | SMTP authentication password; required to enable password reset |
| `EMAIL_FROM` | `str` | — | No | Sender email address used in password reset emails (e.g. `noreply@example.com`); required to enable password reset |
| `SMTP_TLS` | `bool` | `true` | No | Whether to use STARTTLS when connecting to the SMTP server |

Example `.env` for local development:

```dotenv
DATABASE_URL=postgresql+asyncpg://tradesensei:tradesensei@localhost:5432/tradesensei
SECRET_KEY=change-me-to-a-long-random-string
ENVIRONMENT=development
LOG_LEVEL=DEBUG
CORS_ORIGINS=http://localhost:3000

# Optional — Google OAuth 2.0 (omit to disable Google login)
# GOOGLE_CLIENT_ID=
# GOOGLE_CLIENT_SECRET=
# GOOGLE_REDIRECT_URI=http://localhost:8000/api/v1/auth/google/callback

# Optional — Email / SMTP (all four fields required for password reset to work)
# SMTP_HOST=smtp.gmail.com
# SMTP_PORT=587
# SMTP_USER=your-email@gmail.com
# SMTP_PASSWORD=your-app-password
# EMAIL_FROM=your-email@gmail.com
# SMTP_TLS=true
```

---

## Google OAuth setup

To enable Google login locally, create an OAuth 2.0 client in Google Cloud Console and set the three `GOOGLE_*` variables above.

**Step 1 — Create a client ID**

1. Open [Google Cloud Console](https://console.cloud.google.com/) and select (or create) a project.
2. Go to **APIs & Services → Credentials → Create Credentials → OAuth 2.0 Client ID**.
3. Set the application type to **Web application**.
4. Under **Authorized redirect URIs**, add `http://localhost:8000/api/v1/auth/google/callback` for local development. For production, add the equivalent URI with your public domain, e.g. `https://app.example.com/api/v1/auth/google/callback`.
5. Click **Create** and copy the **Client ID** and **Client Secret** into your `.env` file.

**Step 2 — Set the frontend secret**

The frontend uses NextAuth to manage session state. Generate a random secret and add it to `frontend/.env.local`:

```bash
openssl rand -base64 32
```

```dotenv
# frontend/.env.local
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_STORAGE_ACCESS_MODE=proxy
NEXT_PUBLIC_GOOGLE_CLIENT_ID=<same value as GOOGLE_CLIENT_ID>
NEXTAUTH_SECRET=<output of the openssl command above>
NEXTAUTH_URL=http://localhost:3000
```

**Behavior without Google credentials**

If `GOOGLE_CLIENT_ID` or `GOOGLE_CLIENT_SECRET` is not set, `GET /api/v1/auth/google` returns `503 Service Unavailable`. The "Continue with Google" button is still rendered in the UI but the redirect will fail. Password-based login continues to work normally.

---

## Email / SMTP setup (Password Reset)

To enable password reset functionality, configure SMTP. **All four fields must be set**:
- `SMTP_HOST`
- `SMTP_USER`
- `SMTP_PASSWORD`
- `EMAIL_FROM`

Without all four, the "Forgot password?" link is hidden from the login form.

### Using Gmail

1. Enable **2-Step Verification** on your Google account.
2. Generate an [App Password](https://myaccount.google.com/apppasswords) (select "Mail" and "Windows Computer").
3. Copy the generated 16-character password and add to `.env`:

```dotenv
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=your-email@gmail.com
SMTP_PASSWORD=your-16-char-app-password
EMAIL_FROM=your-email@gmail.com
SMTP_TLS=true
```

### Using other SMTP providers

Replace `SMTP_HOST` and credentials with your provider's details. For example, SendGrid:

```dotenv
SMTP_HOST=smtp.sendgrid.net
SMTP_PORT=587
SMTP_USER=apikey
SMTP_PASSWORD=SG.your-sendgrid-api-key
EMAIL_FROM=noreply@example.com
SMTP_TLS=true
```

### Testing password reset locally

1. Set all SMTP variables above.
2. Restart the backend: `docker compose restart backend`
3. Navigate to `/login` and click "Forgot password?"
4. Enter your email and submit the form.
5. Check your inbox for the password reset link (valid for 1 hour).

If emails are not arriving:
- Check backend logs: `docker compose logs backend | grep -i email`
- Verify SMTP credentials are correct
- Some providers block connections from Docker — add the Docker container IP to your SMTP whitelist if needed

---

## Running the database locally

The project uses TimescaleDB (a PostgreSQL extension). The `docker-compose.yml`
at the project root defines the `db` service.

```bash
# From the project root (tradesensei/)
docker compose up -d db
```

The database is reachable at `localhost:5432` with:

- **User**: `tradesensei`
- **Password**: `tradesensei`
- **Database**: `tradesensei`

To reset the database completely (destroys all data):

```bash
docker compose down -v
docker compose up -d db
```

---

## Running migrations

Migrations live in `backend/alembic/versions/`. Always run them from the
`backend/` directory so Alembic can locate `alembic.ini`.

```bash
# Apply all pending migrations
uv run alembic upgrade head

# Check current migration state
uv run alembic current

# Roll back the last migration
uv run alembic downgrade -1
```

The `DATABASE_URL` env var must be set before running any Alembic command.
In local development this is picked up automatically from `backend/.env`.

### Portfolio migration notes

The portfolio core data model introduces a mandatory `portfolio_id` on every
account and adds portfolio-scoped API paths.

- `alembic upgrade head` creates one `Default Portfolio` per existing user and
  links all existing accounts to it.
- After the migration, `accounts.portfolio_id` is enforced as non-null.
- The previous unscoped endpoints now return `410 Gone`; update clients to the
  new portfolio-scoped URLs.

Examples:

```text
GET  /api/v1/portfolios
POST /api/v1/portfolios
GET  /api/v1/portfolios/{portfolio_id}/accounts
GET  /api/v1/portfolios/{portfolio_id}/trades
GET  /api/v1/portfolios/{portfolio_id}/metrics/summary
GET  /api/v1/portfolios/{portfolio_id}/timeseries/daily-pnl
POST /api/v1/portfolios/{portfolio_id}/imports/upload
```

---

## Running tests

Tests are in `backend/tests/`. The suite is split into two groups:

### Unit tests (no database required)

These test business logic in isolation using mocks.

```bash
cd backend
uv run pytest tests/test_trade_schemas.py tests/test_trade_service.py -v
```

### Integration tests (database required)

Integration tests hit a real TimescaleDB instance. Start the database first,
then apply migrations before running.

```bash
# Start DB and apply migrations
docker compose up -d db
uv run alembic upgrade head

# Run integration tests
uv run pytest -m integration -v
```

### Full suite with coverage

```bash
uv run pytest --cov=app --cov-report=term-missing
```

The coverage target for services and schemas is **≥ 80%**.

### Test markers

| Marker | Description |
|---|---|
| `unit` | Fast tests with no external dependencies |
| `integration` | Tests that require a live database |

Exclude integration tests in environments without a database:

```bash
uv run pytest -m "not integration"
```

### Frontend validation

Run the frontend validation gates from `frontend/`:

```bash
npm ci
npm run lint
npx tsc --noEmit --incremental false
npm test -- --runInBand
```

The lint script uses ESLint flat configuration; Next.js 16 no longer provides `next lint`. Generated OpenAPI files matching `lib/api/**/*.gen.ts` are excluded from ESLint, but TypeScript still checks them. Regenerate those files rather than editing them by hand.

### End-to-end tests

Install frontend dependencies as described above, then run the following from the repository root with the local stack already running at `http://localhost:3000` (frontend) and `http://localhost:8000` (API). The root TypeScript configuration checks E2E files separately from the frontend application:

```bash
npm ci
npx playwright install chromium --with-deps
./frontend/node_modules/.bin/tsc --project tsconfig.playwright.json --noEmit --incremental false
npm run test:e2e -- --retries=0
```

`playwright.config.ts` loads `tsconfig.playwright.json`, which resolves every `@playwright/test` import to the root test runtime. Separate root and frontend Playwright versions work without dependency symlinks or version alignment; normal frontend builds keep their own configuration. Runs are headless by default, the HTML report does not open automatically, and the JSON report is written to `test-results/results.json`. Use `npm run test:e2e:report` to open the HTML report when needed.

---

## Linting and type checking

All checks must pass before opening a pull request. They run automatically in
CI on every push to `main`.

### Ruff (lint + format)

```bash
# Check for lint errors
uv run ruff check app/

# Check formatting
uv run ruff format --check app/

# Auto-fix lint errors and reformat
uv run ruff check --fix app/ && uv run ruff format app/
```

### mypy (strict type checking)

```bash
uv run mypy --strict app/
```

The `pyproject.toml` enforces `line-length = 88` and selects rule sets `E`,
`F`, `I`, `UP`, `B`, and `SIM`. No `type: ignore` comments are allowed unless
accompanied by a code reference explaining why.

---

## Docker build

The `backend/Dockerfile` uses multi-stage builds with three named targets.

### Development image (with hot-reload)

```bash
# From the backend/ directory
docker build --target development -t tradesensei-backend:dev .
```

### Production image (minimal, non-root)

```bash
docker build --target production -t tradesensei-backend:latest .
```

To run the full stack with Docker Compose (backend + DB, frontend optional):

```bash
# From the project root
docker compose up -d

# Optionally include the frontend (Iteration 5+)
docker compose --profile frontend up -d
```

---

## Project structure

```
backend/
├── app/
│   ├── api/          # FastAPI route handlers — HTTP logic only, no business rules
│   │   └── v1/       # Versioned router; all endpoints live under /api/v1/
│   ├── services/     # Business logic layer — orchestrates repositories, owns transactions
│   ├── repositories/ # Data access layer — SQLAlchemy queries only, no business logic
│   ├── models/       # SQLAlchemy ORM models mapping to database tables
│   ├── schemas/      # Pydantic schemas (request/response DTOs); ORM models are never exposed directly
│   ├── core/         # App-wide concerns: config.py, database.py, exceptions.py, constants.py
│   ├── utils/        # Pure helper functions with no external dependencies
│   └── main.py       # Application factory (create_app)
├── alembic/          # Alembic migration environment and version scripts
├── tests/            # pytest test suite (unit + integration)
├── Dockerfile        # Multi-stage build: builder → development → production
├── pyproject.toml    # Project metadata, dependencies, ruff and mypy config
└── alembic.ini       # Alembic configuration (script_location, logging)
```

The strict layer rule: **route handlers call services; services call
repositories; repositories call the database.** No layer may skip a level.

---

## Adding a new resource

Follow this checklist in order when adding a new resource (for example,
`Playbook`). Each step maps to a layer in the architecture.

**1. ORM model** — `app/models/<resource>.py`

Define the SQLAlchemy model. Use `NUMERIC_PRECISION` / `NUMERIC_SCALE` from
`core/constants.py` for monetary columns. Add a TimescaleDB hypertable comment
if the table is time-series.

```python
# app/models/playbook.py
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class Playbook(Base):
    __tablename__ = "playbooks"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
```

**2. Pydantic schemas** — `app/schemas/<resource>.py`

Create `<Resource>Create`, `<Resource>Update`, and `<Resource>Response`
schemas. All response schemas must be wrapped in `ResponseEnvelope` at the
route level.

**3. Repository** — `app/repositories/<resource>.py`

Write async methods for `get`, `list`, `create`, `update`, `delete`.
No business logic here — only SQLAlchemy queries.

**4. Service** — `app/services/<resource>.py`

Implement business rules. Call the repository. Manage `commit` / `rollback`.
Raise domain exceptions from `core/exceptions.py` (never HTTP exceptions).

**5. API router** — `app/api/v1/<resource>.py`

Register the router in `app/api/v1/router.py`. Use the correct HTTP methods
and status codes (201 for create, 204 for delete). Inject `AsyncSession` via
`Depends(get_session_with_rls)`, or `SessionDep` on public routes.

**6. Tests**

- Add unit tests in `tests/test_<resource>_service.py` (mock the repository).
- Add integration tests in `tests/test_<resource>_api.py` (use the `client`
  fixture from `conftest.py`).

**7. Migration**

```bash
uv run alembic revision --autogenerate -m "add playbooks table"
# Review the generated file in alembic/versions/ before applying
uv run alembic upgrade head
```

Check the generated migration manually — autogenerate does not detect
TimescaleDB hypertable calls or custom index types. Add those by hand if needed.


---

## S3 image upload pattern

Trade Sensei uses a two-step presigned-URL flow for attaching images to domain
entities (currently **trades** and **daily check-ins**). The same service
class (`StorageService`) is reused by both domains.

### Flow

```
1. Client  →  POST /api/v1/trades/upload-url  { content_type, filename }
             ← { presigned_url, key }

2. Client  →  PUT <presigned_url>  (binary file, no auth header)
             ← 200 from S3

3. Client  →  PATCH /api/v1/trades/{id}  { image_urls: [..., key] }

4. Client  →  GET /api/v1/portfolios/{portfolio_id}/trades/{trade_id}
             ← { image_urls: [<presigned-get-url>, ...] }
```

The backend is stateless throughout — it only generates the presigned URL and
validates that any stored image reference is in `{bucket}/{key}` format.
Read responses return short-lived presigned GET URLs generated server-side.

### Backend files

| File | Role |
|------|------|
| `app/services/storage_service.py` | Generates presigned PUT and GET URLs via `boto3` |
| `app/api/v1/trades.py` — `POST /upload-url` | Trade image upload URL endpoint |
| `app/api/v1/checkins.py` — `POST /screenshot-upload-url` | Check-in screenshot upload URL endpoint |
| `app/schemas/trade.py` — `validate_image_urls` | Validates `image_urls` entries use `{bucket}/{key}` |
| `app/schemas/*` read models | Convert stored `{bucket}/{key}` refs into presigned GET URLs |

### Adding the pattern to a new entity

1. Add a JSONB `image_urls` column (default `[]`) via an Alembic migration.
2. Add a `field_validator("image_urls")` in the Pydantic update schema that
   validates each entry uses `{bucket}/{key}` format.
3. Add an `upload-url` POST endpoint that calls `StorageService.generate_upload_url()`.
   Return HTTP 503 when storage is disabled.
4. The frontend uses the standard two-step flow: request URL → PUT file → PATCH entity.
5. Ensure read/list schemas return presigned GET URLs from stored refs.

### Presigned GET expiry defaults

- Trades and daily check-ins: 1 hour (`3600s`)
- Playbook attachments: 4 hours (`14400s`)

### Environment variables

| Variable | Description |
|---|---|
| `STORAGE_BACKEND` | `s3` to enable; empty to disable |
| `STORAGE_BUCKET` | S3 bucket name |
| `STORAGE_PROXY_URL` | Preferred base URL for generated presigned URLs (must be reachable by the Next.js server) |
| `STORAGE_PUBLIC_URL` | Deprecated alias for `STORAGE_PROXY_URL` (kept for backward compatibility) |
| `STORAGE_ACCESS_KEY` | S3 access key ID |
| `STORAGE_SECRET_KEY` | S3 secret access key |
| `STORAGE_ENDPOINT_URL` | Override endpoint for S3-compatible services (MinIO, Cloudflare R2, etc.) |

---

## Object Storage

Screenshots (daily check-ins) and trade images are uploaded via a presigned S3-compatible flow. The feature is **optional** — leaving `STORAGE_BACKEND` empty disables uploads gracefully (all upload endpoints return HTTP 503). The rest of the application functions normally without storage configured.

The backend reads six environment variables:

| Variable | Purpose |
|---|---|
| `NEXT_PUBLIC_STORAGE_ACCESS_MODE` | Frontend storage mode: `proxy` (default, routes all presigned URLs through `/api/storage-proxy`) or `direct` (browser calls storage URL directly) |
| `STORAGE_BACKEND` | Set to `s3` to enable; leave empty to disable |
| `STORAGE_BUCKET` | Bucket name |
| `STORAGE_PROXY_URL` | Presigned URL base host for backend-generated signatures — **must be reachable by the Next.js server** |
| `STORAGE_PUBLIC_URL` | Deprecated alias for `STORAGE_PROXY_URL` |
| `STORAGE_ACCESS_KEY` | Access key / key ID |
| `STORAGE_SECRET_KEY` | Secret key |
| `STORAGE_ENDPOINT_URL` | S3 endpoint URL (leave empty for AWS S3) |

> **Important:** `STORAGE_PROXY_URL` must use a hostname reachable from the Next.js server runtime (container/pod), because uploads/downloads in `proxy` mode are tunnelled through `/api/storage-proxy`.

### Option 1: SeaweedFS (self-hosted, bundled)

SeaweedFS is included in the Docker Compose stack as a zero-config self-hosted option. Start it with the `storage` profile:

```bash
docker compose --profile storage up -d
```

When using the default local `docker-compose.yml`, SeaweedFS is part of the
main stack and must be running for screenshot/image uploads. Verify with:

```bash
docker compose ps seaweedfs
```

If the service is missing or exited, start/restart it:

```bash
docker compose up -d seaweedfs storage-init
```

Then set these variables in `backend/.env` or your shell:

```dotenv
STORAGE_BACKEND=s3
STORAGE_BUCKET=tradesensei
STORAGE_PROXY_URL=http://seaweedfs:8333
STORAGE_ACCESS_KEY=any
STORAGE_SECRET_KEY=any
STORAGE_ENDPOINT_URL=http://seaweedfs:8333
```

`STORAGE_ENDPOINT_URL` and `STORAGE_PROXY_URL` can both use the Docker-internal hostname (`seaweedfs:8333`) when backend and frontend run in the same Docker network.

For production with SeaweedFS, proxy `/storage/` via Nginx to `http://seaweedfs:8333` and set:

```dotenv
STORAGE_PROXY_URL=https://yourdomain.com/storage/tradesensei
```

### Option 2: AWS S3

1. Create a bucket in the [AWS S3 console](https://s3.console.aws.amazon.com/).
2. Create an IAM user with `s3:PutObject` and `s3:GetObject` permissions on the bucket.
3. Set:

```dotenv
STORAGE_BACKEND=s3
STORAGE_BUCKET=your-bucket-name
STORAGE_PROXY_URL=https://your-bucket-name.s3.<region>.amazonaws.com
STORAGE_ACCESS_KEY=<IAM access key>
STORAGE_SECRET_KEY=<IAM secret key>
STORAGE_ENDPOINT_URL=   # leave empty for AWS
```

### Option 3: Cloudflare R2

R2 has no egress fees. Setup:

1. In the [R2 dashboard](https://dash.cloudflare.com/), create a bucket and an API token with "Object Read & Write" permissions.
2. Find your Account ID in the R2 dashboard sidebar.
3. Set:

```dotenv
STORAGE_BACKEND=s3
STORAGE_BUCKET=your-bucket-name
STORAGE_PROXY_URL=https://pub-<hash>.r2.dev   # or your custom domain
STORAGE_ACCESS_KEY=<R2 Access Key ID>
STORAGE_SECRET_KEY=<R2 Secret Access Key>
STORAGE_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com
```

Keep the bucket **private** (do not enable "Public access"). Use presigned GET URLs for downloads — see the [Object storage security](#object-storage-security--preventing-cross-user-file-access) section below.

### Option 4: Hetzner Object Storage

```dotenv
STORAGE_BACKEND=s3
STORAGE_BUCKET=your-bucket-name
STORAGE_PROXY_URL=https://your-bucket-name.<region>.your-objectstorage.com
STORAGE_ACCESS_KEY=<access key>
STORAGE_SECRET_KEY=<secret key>
STORAGE_ENDPOINT_URL=https://<region>.your-objectstorage.com
```

Available regions: `nbg1`, `fsn1`, `hel1`.

### Option 5: Backblaze B2

Create an App Key with "Read and Write" access to the bucket in the [B2 dashboard](https://secure.backblaze.com/b2_buckets.htm).

```dotenv
STORAGE_BACKEND=s3
STORAGE_BUCKET=your-bucket-name
STORAGE_PROXY_URL=https://f<number>.backblazeb2.com/file/your-bucket-name
STORAGE_ACCESS_KEY=<keyID>
STORAGE_SECRET_KEY=<applicationKey>
STORAGE_ENDPOINT_URL=https://s3.<region>.backblazeb2.com
```

### Disabling uploads

Leave `STORAGE_BACKEND` empty (the default). All upload endpoints return HTTP 503 and no storage credentials are required. The rest of the application — trade journaling, metrics, playbooks — functions normally. This is the default behaviour for new deployments.

---

## Object storage security — preventing cross-user file access

TradeSensei is a multi-user application. Each user's uploaded files (trade images, check-in screenshots) must not be accessible by other users.

The backend enforces per-user isolation at the application layer: every object key embeds the uploading user's ID, and presigned URLs are issued only after the request is authenticated. However, **this protection only works if the storage bucket is not publicly readable**. A public-read bucket means anyone who obtains or guesses a URL can download the file — bypassing all backend auth.

### The risk: public-read buckets

Several storage providers (Cloudflare R2, AWS S3, SeaweedFS) allow you to make an entire bucket publicly readable. This is convenient for static assets but **must not be used here** because:

- Presigned PUT URLs embed the object key in the URL — an attacker who intercepts or guesses the pattern can construct GET URLs for other users' objects.
- Object keys follow a predictable pattern (`trades/{user_id}/...`). A `user_id` is not a secret.

### Required: private bucket + presigned GET

The secure configuration is:

1. **Bucket access: private** (no public-read ACL).
2. **Upload flow**: client uses a presigned PUT URL issued by the backend (already implemented).
3. **Download flow**: backend returns presigned GET URLs in read/list responses after ownership checks in authenticated entity endpoints.

### Provider-specific configuration

#### SeaweedFS (self-hosted, bundled)

The `docker-compose.yml` creates the bucket **without** a `public-read` ACL. This is the correct default. Do not add `--acl public-read` to the `storage-init` command.

SeaweedFS does not support signed GET URLs natively via standard presign without additional IAM configuration. The current safe fallback for local development is to proxy object access through the backend or to keep SeaweedFS on a private network (not exposed to the internet).

For production, place SeaweedFS behind a reverse proxy (Nginx) and **do not expose port 8333 publicly**. The backend reaches SeaweedFS over the internal Docker/Kubernetes network; browsers never talk to SeaweedFS directly for reads.

```
# Nginx example: expose only the backend, not SeaweedFS directly
location /storage/ {
    # Only the backend should proxy here — do not expose this publicly
    deny all;
}
```

#### AWS S3

1. Create the bucket with **Block Public Access** enabled (the default for new buckets since 2023).
2. Do **not** add a `s3:GetObject` bucket policy with `Principal: "*"`.
3. The IAM user / role used by the backend needs only `s3:PutObject` and `s3:GetObject` (scoped to the bucket).

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::your-bucket-name/*"
    }
  ]
}
```

Presigned GET URLs generated by the backend will work because the backend holds credentials — the bucket does not need to be public.

#### Cloudflare R2

In the R2 dashboard, **do not enable "Public access"** on the bucket. Keep the bucket private. Presigned GET URLs work with private buckets as long as the API token has `Object Read` permission.

> Note: the dev-guide section "Option 3: Cloudflare R2" previously said to enable public access for the `r2.dev` URL. This is only acceptable if files are non-sensitive (e.g. public marketing assets). For TradeSensei, keep the bucket private and use presigned GET URLs instead.

#### Hetzner Object Storage / Backblaze B2

Both services default to private buckets. Do not change the default ACL. Presigned URLs work with private buckets.

### Checking your current setup

Run this against your bucket to verify it is not publicly readable:

```bash
# AWS S3
aws s3api get-bucket-policy-status --bucket your-bucket-name
# "IsPublic" must be false

# SeaweedFS (local)
aws --endpoint-url http://localhost:8333 s3api get-bucket-acl --bucket tradesensei
# "URI": "http://acs.amazonaws.com/groups/global/AllUsers" must NOT appear with "READ" permission
```

### Current state: presigned GET is implemented

The backend now issues presigned **PUT** URLs for upload endpoints and returns
presigned **GET** URLs in authenticated read/list responses for:

- Daily check-ins (`screenshot_urls`, 1h expiry)
- Trades (`image_urls`, 1h expiry)
- Playbook attachments (`storage_url`, 4h expiry)

Buckets must still remain private; presigned URLs are the intended read path.

## Schwab OAuth Setup

Trade Sensei supports linking individual Charles Schwab accounts using OAuth. 
There are two connection modes: **paste** (default) and **callback**.

### 1. Obtaining Per-Account App Credentials
To connect a Schwab account, the user must first register an App on the Schwab Developer Portal.
1. Create a new App in the Schwab Developer Portal.
2. If using `paste` mode, set the Callback URL exactly to `https://127.0.0.1`.
3. If using `callback` mode, set the Callback URL exactly to your backend domain (e.g., `https://api.tradesensei.com/api/v1/broker/schwab/callback`). Note: This requires TLS (https) ingress.
4. Copy the "App Key" and "App Secret". These will be saved in Trade Sensei per-account.

### 2. Paste Mode (`SCHWAB_OAUTH_MODE=paste`)
This is the default mode for local development. 
- The user clicks "Connect Schwab".
- They are redirected to the Schwab login page.
- After logging in, the browser redirects to a broken `https://127.0.0.1/?code=...` page.
- The user copies the entire URL from the address bar.
- The user returns to Trade Sensei and pastes the URL into the input field to complete the connection.

### 3. Callback Mode (`SCHWAB_OAUTH_MODE=callback`)
This mode requires a public HTTPS domain.
- The `SCHWAB_REDIRECT_URI` environment variable must be set (e.g. `https://api.tradesensei.com/api/v1/broker/schwab/callback`).
- The user clicks "Connect Schwab".
- They are redirected to the Schwab login page.
- After logging in, Schwab redirects the user to the backend `/api/v1/broker/schwab/callback` endpoint.
- The backend completes the OAuth exchange and automatically redirects the user back to the Trade Sensei frontend with a success/error status.

### 4. Reconnect on Refresh Expiry
Schwab refresh tokens expire after 7 days.
- During routine syncs, the backend will attempt to use the stored access token.
- If expired, the backend automatically exchanges the refresh token for a new access token (and stores it).
- If the refresh token is expired (meaning the user hasn't synced in >7 days), the backend raises a `ConfigurationError`.
- The frontend surfaces this as a neutral prompt to "Reconnect" the account rather than a hard error.

### 5. Optional external token service (`remote` token source)

By default every Schwab account uses the local OAuth flow described above (`schwab_token_source` is `local` or missing). An account can instead be switched to `remote`: it then takes short-lived access tokens from an optional, external Schwab token service and stores no Schwab login of its own. Local mode needs no token service and no extra setting.

The token source is an account property, handled like the other broker credentials (encrypted in `account_properties`, edited in the account dialogs, readable by the owner). The three keys exist in lowercase only; other casings are rejected with HTTP 422.

| Account property | Meaning |
|---|---|
| `schwab_token_source` | `local` (default) or `remote` |
| `schwab_token_service_url` | Client URL copied from the token service, `<base>/v1/schwab/apps/<app_id>`. The plain base URL is still accepted; the app identifier then comes from `SCHWAB_TOKEN_SERVICE_APP_ID`. Required for `remote`. |
| `schwab_token_service_api_key` | API key of this client at the token service. Required for `remote`. |

Three optional instance settings (environment variables) tune the client:

| Variable | Default | Meaning |
|---|---|---|
| `SCHWAB_TOKEN_SERVICE_APP_ID` | `default` | App identifier used in `/v1/schwab/apps/{app_id}/...` when the account URL carries none. An app identifier in the URL wins. |
| `SCHWAB_TOKEN_SERVICE_TIMEOUT_SECONDS` | `5` | Timeout of every token-service request |
| `SCHWAB_TOKEN_REFRESH_MARGIN_SECONDS` | `120` | A cached token is renewed when fewer seconds remain. Must be below 300. |

**URL rule.** `schwab_token_service_url` must use `https`. Plain `http` is accepted only for hosts ending in `.svc` or `.svc.cluster.local`. The URL must not contain user information, a query or a fragment. Its path is either the plain base path or ends in `/v1/schwab/apps/<app_id>` (`app_id` matching `[a-z0-9][a-z0-9-]{0,62}`, trailing slash allowed); any other path containing `/v1/schwab` (for example one ending in `/access-token` or `/status`) is rejected. The rule is checked when the account is saved (HTTP 422) and before every request. The client does not follow redirects. There is no host allow-list; operators who expose an instance to untrusted users can restrict egress at the network level.

**Behavior.** Tokens are kept in process memory only. A Schwab 401 triggers one forced refresh and one retry per sync or test. For remote accounts the local routes `authorize`, `complete` and `disconnect` answer HTTP 409 with `code` `SCHWAB_TOKEN_SOURCE_REMOTE`. A sync or connection test answers HTTP 409 with `code` `SCHWAB_TOKEN_SERVICE_REAUTH_REQUIRED` when the token service needs a new Schwab login. Switching the source deletes nothing.

---

## Scheduled Broker Sync

Accounts whose broker adapter sets `supports_scheduled_sync = True` (`ibkr`, `schwab`, `snaptrade`) can run automatic daily syncs directly inside the backend without external cron jobs.

### Per-account settings (`accounts.settings` JSONB)

| Field | Default | Notes |
|---|---|---|
| `scheduled_sync_enabled` | `false` | Switching on runs a connection test; switching off pauses without a test and keeps the other fields. Unsupported brokers (`manual`, `generic`) return HTTP 422. |
| `scheduled_sync_time` | `"07:00"` | Local wall-clock time in 24-hour `HH:MM` format. |
| `scheduled_sync_weekdays` | `[0, 1, 2, 3, 4]` | `0` = Monday through `6` = Sunday (non-empty, sorted, no duplicates). |
| `scheduled_sync_timezone` | `"UTC"` | Valid IANA time zone name sent by the browser when enabled. |
| `scheduled_sync_lookback_days` | `7` | Past days fetched per run (`1–30`; UI offers `2`, `7`, `14`, `30`). |

### Runtime & RLS

- `app/services/scheduled_sync.py` runs inside the FastAPI lifespan and polls every 60 seconds.
- A run is due on a selected weekday once its local scheduled time passed less than 60 minutes ago (including across midnight, using the scheduled day's weekday and `slot_date`). Missed days beyond 60 minutes are skipped and caught up by the next run's lookback (`max(lookback_days, days_since_last_success + 1)`, capped at 365 days).
- Because `accounts`, `trades` and `broker_import_runs` enforce Row-Level Security on `app.current_user_id`, the scheduler lists active user IDs from `users` first and executes `SET LOCAL app.current_user_id` inside each transaction.
- Runs are claimed atomically via the partial unique index on `broker_import_runs (account_id, slot_date)` for `trigger = 'scheduled'`, so multiple backend workers execute each day once.
- Each run calls `BrokerService.sync_account()` with `overwrite_manually_edited=False` and both `days` and `from_date`, bounded to **10 minutes** (`SCHEDULED_SYNC_TIMEOUT_SECONDS = 600`). Failures are committed separately from rolled-back imports, redacted of account credentials and URL query secrets, and never retried automatically that day.
- `AccountRead` exposes `last_sync_success` (with `trades_created` and `executions_created`) and `last_sync_error`. Any `running` row older than **30 minutes** (`SCHEDULED_SYNC_STALE_RUNNING_MINUTES = 30`) is reported as `"Interrupted"`.
- Manual and scheduled imports serialize per account via `AccountRepository.lock_by_id()` inside `ImportService.import_trades()` and `fresh_start_import()`.

### IBKR Flex client behavior

- `FlexImportService` sends the period override `p` as a clamped number of past days (`1–365`) rather than a `YYYYMMDD` date string.
- Error code `1018` is handled as rate limiting (`RateLimitError`); `1019` means generation is still in progress and continues polling.
- Polling runs every **10 seconds** for at most **6 attempts** (within IBKR's 10 req/min limit).
- HTTP errors keep only the status code (never URLs or tokens), and the `httpx` and `httpcore` loggers are configured at `WARNING`.

