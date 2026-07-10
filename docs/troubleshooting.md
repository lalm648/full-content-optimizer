# Troubleshooting

## API does not start

Check:

```bash
docker compose logs api
```

Common causes:

- invalid or missing `.env` values
- PostgreSQL or Redis not healthy yet
- migration errors during `alembic upgrade head`
- seed-script failure during `python -m app.seed`

## Frontend build fails

Run:

```bash
cd frontend
npm install
npm run build
```

If the build still fails:

- verify `NEXT_PUBLIC_API_URL` is set correctly
- remove stale `.next/` output and rebuild
- confirm TypeScript path aliases still match `tsconfig.json`

## Login succeeds but pages redirect back to login

Check:

- API is reachable at `NEXT_PUBLIC_API_URL`
- `/api/auth/login` returns an access token
- `/api/auth/me` is reachable with that token
- cookie security settings match the environment (`APP_ENV=production` enables secure cookies)

## Shopify connection errors

Check:

- shop domain format ends with `.myshopify.com`
- access token is valid for the configured Admin API version
- `SHOPIFY_WEBHOOK_SECRET` is set if webhook verification is required
- store connection health under `Stores`

## Imports fail

Check:

- file extension is one of `.csv`, `.xlsx`, `.xls`, `.txt`, `.tsv`
- file size is below `MAX_UPLOAD_MB`
- the file has a detectable header row
- the uploaded file encoding and delimiter were sniffed correctly

## Workers appear idle

Check:

```bash
docker compose logs worker-default
docker compose logs worker-generation
docker compose logs worker-shopify
docker compose logs beat
```

Also verify:

- Redis is healthy
- queue names match the task routing you expect
- `/api/system/queues` shows workers online

## Exports or pushes are blocked

Typical causes:

- content is not yet approved
- validation found critical export issues
- the store lacks an active Shopify connection
- a prior job is still running or failed and needs operator review
