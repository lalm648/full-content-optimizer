# Catalyst

AI e-commerce content operations platform for Shopify and CSV-driven catalogs. The stack combines FastAPI, PostgreSQL, Redis, Celery workers, and a Next.js operations console for imports, drafting, approvals, audits, exports, and Shopify push workflows.

## Stack

- Backend: FastAPI, SQLAlchemy 2.0, Alembic, PostgreSQL, Redis, Celery
- Frontend: Next.js 14 App Router, React 18, TypeScript, Tailwind CSS, TanStack Query
- Infra: Docker Compose, Nginx reverse proxy, daily PostgreSQL backups

## Repository Layout

```text
backend/   API, workers, models, services, tests, seed script, Alembic
frontend/  Next.js operator console
nginx/     Reverse proxy config
docs/      Deployment, user guide, troubleshooting
```

## Quick Start

### 1. Configure environment

Copy `.env.example` to `.env` and adjust secrets as needed.

For Docker Compose, these are the most important values:

```env
APP_ENV=development
SECRET_KEY=replace-this
ENCRYPTION_KEY=replace-this
POSTGRES_DB=catalyst
POSTGRES_USER=catalyst
POSTGRES_PASSWORD=change-me-db-password
CORS_ORIGINS=http://localhost:3000,http://localhost
SHOPIFY_WEBHOOK_SECRET=
```

Notes:

- `ENCRYPTION_KEY` is used to encrypt stored credentials such as Shopify tokens and provider API keys.
- Leave `NEXT_PUBLIC_API_URL` blank when you serve the app through Nginx on the same origin. The frontend will use `/api/...`.
- Set `NEXT_PUBLIC_API_URL=http://localhost:8000` only when running the frontend separately from the API during local development.
- Backend settings are loaded from `.env` through `backend/app/core/config.py`.
- The checked-in `.env.example` uses Docker hostnames such as `postgres` and `redis`. If you run the backend outside Docker, switch those to `localhost`.

### 2a. Start the full stack without Docker (recommended on laptops)

If you prefer not to run Docker locally (it can be heavy on a MacBook), use the
native launcher. It installs and starts PostgreSQL 16 + Redis via Homebrew,
creates the database, runs migrations and seed data, then launches the API,
a Celery worker, the beat scheduler, and the Next.js dev server together:

```bash
bash run-local.sh
```

Open `http://localhost:3000` (web) and `http://localhost:8000/api/docs` (API).
`Ctrl+C` stops the app processes; Postgres/Redis keep running in the background
(`brew services stop postgresql@16 redis` to stop them too).

### 2b. Start the full stack with Docker

```bash
docker compose up --build
```

On macOS or Linux, the same startup is available through the root launcher:

```bash
bash run-dev.sh
```

This starts PostgreSQL, Redis, FastAPI, Celery workers, Next.js, and Nginx together. Open
`http://localhost` after the containers become healthy. Stop the stack with `Ctrl+C`.

Services exposed locally:

- Web console: `http://localhost`
- API health: `http://localhost:8000/health`
- API docs: `http://localhost:8000/api/docs`

Startup behavior:

- `api` runs Alembic migrations on boot.
- `api` then executes `python -m app.seed`.
- Celery workers wait for the API healthcheck.
- `backup` writes daily `pg_dump` archives and keeps the latest 14.

### 3. Run backend tests

```bash
cd backend
pytest
```

### 4. Run frontend locally without Docker

```bash
cd frontend
npm install
npm run build
npm run dev
```

If the backend is also running outside Docker, make sure:

```env
POSTGRES_HOST=localhost
REDIS_URL=redis://localhost:6379/0
CELERY_BROKER_URL=redis://localhost:6379/1
CELERY_RESULT_BACKEND=redis://localhost:6379/2
NEXT_PUBLIC_API_URL=http://localhost:8000
```

## Main Workflows

- Import a Shopify or generic product CSV through the Imports area.
- Review parsed batches and confirm product ingestion.
- Generate content drafts per field or through generation jobs.
- Approve or reject drafts.
- Run audits and duplicate detection.
- Export approved content back to CSV.
- Push approved fields to Shopify through queued update jobs.

## Documentation

- [Deployment](docs/deployment.md)
- [User Guide](docs/user-guide.md)
- [Troubleshooting](docs/troubleshooting.md)

## Current Verification

- Backend test suite present with 52 unit tests as previously handed off.
- Frontend production build passes with `npm run build` on July 10, 2026.
