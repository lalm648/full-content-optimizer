# Deployment

## Topology

`docker-compose.yml` defines these services:

- `postgres`
- `redis`
- `api`
- `worker-default`
- `worker-generation`
- `worker-shopify`
- `beat`
- `web`
- `nginx`
- `backup`

Nginx fronts the stack on port `80`, proxies `/api` to FastAPI and `/` to the Next.js web app.

## Environment Variables

Define the root `.env` file before deployment:

```env
APP_ENV=production
SECRET_KEY=strong-random-value
ENCRYPTION_KEY=strong-random-value
POSTGRES_DB=catalyst
POSTGRES_USER=catalyst
POSTGRES_PASSWORD=strong-db-password
NEXT_PUBLIC_API_URL=https://your-domain.example
CORS_ORIGINS=https://your-domain.example
SHOPIFY_WEBHOOK_SECRET=shopify-webhook-secret
SENTRY_DSN=
```

Recommended additions for production:

- Use a strong `SECRET_KEY`.
- Use a strong `ENCRYPTION_KEY`.
- Keep `POSTGRES_PASSWORD` out of source control.
- Set `APP_ENV=production` so secure cookie behavior is enabled.
- Set `CORS_ORIGINS` to the exact production origin list.

## Deploy

```bash
docker compose up -d --build
```

Then verify:

```bash
curl http://localhost:8000/health
curl http://localhost:8000/health/deep
```

## Data Persistence

Named Docker volumes:

- `pgdata`: PostgreSQL data
- `redisdata`: Redis append-only data
- `storage`: uploads, exports, immutable originals, Celery beat schedule
- `backups`: daily PostgreSQL dumps

## Operational Notes

- The API container runs Alembic migrations automatically.
- Seed data runs on API container start via `python -m app.seed`.
- The `worker-shopify` queue handles Shopify sync and push jobs separately from generation.
- `backup` keeps the latest 14 dumps by filename age.

## Scaling Notes

- `beat` should remain a single instance.
- Worker containers can be scaled horizontally if queue pressure rises.
- The frontend container is built as a standalone Next.js app.

## Reverse Proxy

Review `nginx/nginx.conf` before production rollout for:

- domain-specific server names
- TLS termination
- body size limits for CSV imports
- proxy timeouts for long-running upstream requests
