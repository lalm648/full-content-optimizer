# Catalyst — AI E-commerce Content Operations Platform

## 1. System Architecture

```
                        ┌────────────────────────────────────────────┐
                        │                  Nginx                     │
                        │   TLS termination · routing · upload cap   │
                        └───────────┬───────────────────┬────────────┘
                                    │ /api, /metrics    │ /
                        ┌───────────▼────────┐  ┌───────▼───────────┐
                        │   FastAPI (API)    │  │  Next.js (Web)    │
                        │  auth · RBAC ·     │  │  React 18 · TS ·  │
                        │  validation · docs │  │  TanStack · Tailwind│
                        └───┬───────────┬────┘  └───────────────────┘
                            │           │
              ┌─────────────▼──┐   ┌────▼──────────────┐
              │  PostgreSQL 16 │   │     Redis 7       │
              │  source of     │   │  broker · result  │
              │  truth · FTS   │   │  cache · ratelimit│
              └─────────────▲──┘   └────▲──────────────┘
                            │           │
        ┌───────────────────┴───────────┴─────────────────────────┐
        │                     Celery Workers                       │
        │  queues: imports · audits · generation · images ·        │
        │  duplicates · seo · handles · shopify_updates · exports  │
        │  · smart_worker    +    Celery Beat (scheduler)          │
        └───────┬──────────────────┬──────────────────┬────────────┘
                │                  │                  │
        ┌───────▼───────┐  ┌───────▼────────┐  ┌──────▼─────────┐
        │ Shopify Admin │  │  AI Providers   │  │  Object storage│
        │ GraphQL (bulk │  │ Ollama · HF TGI │  │ (local volume: │
        │ ops + webhooks│  │ vLLM · OpenAI-  │  │ uploads/expor ts│
        │ + throttle)   │  │ compatible ·    │  │ immutable CSVs)│
        └───────────────┘  │ Anthropic · …   │  └────────────────┘
                           └────────────────┘
```

**Services (docker-compose):** `nginx`, `web` (Next.js), `api` (FastAPI/uvicorn),
`worker-default`, `worker-generation`, `worker-shopify`, `beat` (scheduler),
`postgres`, `redis`, `backup` (pg_dump cron). Each is horizontally scalable except
`beat` (single instance).

## 2. Core design decisions

| Concern | Decision |
|---|---|
| Async jobs | Celery + Redis broker, dedicated queues per workload, acks_late + idempotency keys |
| Scale | Cursor pagination everywhere; Shopify Bulk Operations for >2k products; Polars streaming for CSV; chunked DB bulk upserts (COPY-style `insert().values()` batches of 1–2k) |
| Draft safety | Generated content lives in `generated_fields` (never on `products`); Shopify push and CSV export read **approved** fields only |
| CSV fidelity | Original file stored immutable (sha256-named, read-only). Parsed rows keep `row_index` + `raw_row` JSONB of every original cell. Export = replay original rows, overlay approved fields only |
| Idempotency | Generation idempotency key = sha256(product_id ∙ field ∙ prompt_version ∙ model ∙ input_hash ∙ job_id); unique index prevents duplicates on retry |
| Versioning | `product_content_versions` append-only; rollback = new version pointing at old payload |
| AI safety | JSON-schema validation → guardrail checks (facts, forbidden words, limits, SKU/price immutability) → retry with correction prompt → manual-review flag |
| Secrets | Fernet-encrypted at rest (Shopify tokens, provider API keys); never serialized into API responses |
| RBAC | role → permission strings checked by FastAPI dependency on every protected route |
| Audit | `activity_logs` row for every sensitive mutation (actor, before, after, source, result) |
| Observability | structlog JSON logs, `/health` + `/health/deep`, Prometheus `/metrics`, Sentry DSN hook |

## 3. Repository structure

```
backend/
  app/
    core/        config, security (argon2, JWT, fernet, lockout), logging, rate limiting
    db/          engine/session (sync for workers, async for API), base
    models/      34 tables (see §27 of spec) as SQLAlchemy 2.0 mapped classes
    schemas/     Pydantic v2 request/response models
    api/v1/      routers: auth users stores shopify imports products audits generation
                 drafts approvals duplicates handles exports jobs workers ai_models
                 prompts settings reports smart_worker notifications
    services/    shopify/ (graphql client, bulk ops, sync, push, redirects)
                 imports/ (csv sniffing, polars streaming parser, xlsx)
                 exports/ (row-replay CSV writer, validation)
                 audit/ (scoring engine, issue detectors)
                 duplicates/ (exact + fuzzy + semantic detection, merge plans)
                 handles/ (slugify, transliteration, collision check)
                 ai/ (provider adapters: ollama, openai-compatible, hf, anthropic;
                      fallback chains, throttling, guardrails, prompt rendering)
    workers/     celery app, queue routing, tasks per domain, beat schedule
  alembic/       migrations
  tests/         unit + integration + fixtures (realistic Shopify CSVs)
frontend/
  src/app/       Next.js App Router — one route per sidebar item
  src/components layout (sidebar/topbar), tables, diff viewer, forms, ui/
  src/lib/       typed API client, auth, query hooks
nginx/           reverse proxy config
docs/            user guide, deployment, shopify setup, model setup, troubleshooting
```

## 4. Status state machines

**Product content field:** `imported → needs_content → generation_queued → generating
→ generated_draft → needs_review → (approved | rejected | regeneration_requested)
→ ready_for_shopify → shopify_update_queued → (updated_in_shopify | shopify_update_failed)`
plus `export_ready`, `archived`. Field-level, stored on `generated_fields.status`.

**Jobs:** `pending → running → (paused | completed | failed | cancelled)` with
per-item `generation_job_items.status` and dead-letter after max retries.

## 5. Shopify strategy

- **Read (full sync):** GraphQL Bulk Operation (`bulkOperationRunQuery`) exporting
  products/variants/images/metafields as JSONL; poller task downloads and streams
  into DB in 1k chunks. Handles stores of 100k+ products in one operation.
- **Read (incremental):** `updated_at:>` query via cursor pagination + webhooks
  (`products/update`, `products/create`, `products/delete`) with HMAC verification.
- **Write:** `productUpdate` / `productSet` mutations, batched, cost-aware throttle
  (reads `extensions.cost.throttleStatus`, sleeps to restore). Post-write re-fetch
  verifies the value landed; mismatch ⇒ `shopify_update_failed` + log.
- **Handles:** collision check via `productByHandle`; `urlRedirectCreate` for old→new.

## 6. CSV preservation strategy

1. Upload streamed to disk, sha256 hashed, stored read-only under `storage/originals/`.
2. Sniff encoding (BOM/chardet), delimiter, quoting, line endings, header row.
3. Polars lazy scan in chunks; every row saved with `row_index`, `row_kind`
   (product/variant/image-only), and full `raw_row` JSONB.
4. Products/variants normalized into relational tables *in addition to* raw rows.
5. Export replays raw rows in original order, overlaying only approved generated
   fields onto the correct cells; all other cells byte-preserved. Text columns are
   explicitly typed as Utf8 so SKUs/barcodes keep leading zeros and never become
   scientific notation.
6. Pre-export validation gate (row/product/variant counts, handle & SKU dupes,
   required columns) blocks "Shopify Ready" label on critical failures.

## 7. Security model

Argon2id password hashing · JWT access (30 min) + rotating refresh tokens (httpOnly
cookie) · account lockout (5 fails / 15 min) · optional TOTP 2FA · CSRF token on
cookie-auth mutations · strict CORS · per-user+IP rate limits in Redis · Fernet
encryption for third-party credentials · MIME + extension + size validation on
uploads · SQLAlchemy bound parameters everywhere · HTML sanitization (allowlist)
on rendered descriptions · permission dependency on every route · full audit trail.

## 8. Testing strategy

Unit (services, guardrails, slugify, scoring) → integration (Postgres + Redis via
docker, real Celery eager mode) → API (httpx AsyncClient against app) → E2E happy
paths for Workflows A–E. Golden-file tests assert byte-identical CSV round-trips
with only approved cells changed. Fixtures include a realistic multi-variant
Shopify CSV with image-only rows, BOM, quoted HTML, and leading-zero SKUs.
