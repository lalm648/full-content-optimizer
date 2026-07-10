#!/usr/bin/env bash
# Run the full Catalyst stack natively on macOS — no Docker.
# Requires: Homebrew, Python 3.12+, Node 18+.
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

# ── Prerequisites ────────────────────────────────────────────────────────────
if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew is required for the no-Docker setup: https://brew.sh" >&2
  exit 1
fi

for pkg in postgresql@16 redis; do
  if ! brew list "$pkg" >/dev/null 2>&1; then
    echo "Installing $pkg..."
    brew install "$pkg"
  fi
done

brew services start postgresql@16 >/dev/null
brew services start redis >/dev/null

PSQL="$(brew --prefix postgresql@16)/bin/psql"
CREATEUSER_SQL="DO \$\$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='catalyst') THEN CREATE ROLE catalyst LOGIN PASSWORD 'catalyst'; END IF; END \$\$;"

# Wait for Postgres to accept connections
for i in $(seq 1 30); do
  "$PSQL" -d postgres -c "SELECT 1" >/dev/null 2>&1 && break
  sleep 1
done

"$PSQL" -d postgres -c "$CREATEUSER_SQL" >/dev/null
"$PSQL" -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='catalyst'" | grep -q 1 \
  || "$PSQL" -d postgres -c "CREATE DATABASE catalyst OWNER catalyst" >/dev/null

# ── Environment ──────────────────────────────────────────────────────────────
if [[ ! -f "$ROOT_DIR/.env" ]]; then
  echo "Missing .env — creating one from .env.example with local overrides."
  cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
fi

export POSTGRES_HOST=localhost
export POSTGRES_PORT=5432
export POSTGRES_DB=catalyst
export POSTGRES_USER=catalyst
export POSTGRES_PASSWORD=catalyst
export REDIS_URL=redis://localhost:6379/0
export CELERY_BROKER_URL=redis://localhost:6379/1
export CELERY_RESULT_BACKEND=redis://localhost:6379/2
export STORAGE_DIR="$ROOT_DIR/storage"
mkdir -p "$STORAGE_DIR"

if grep -q "change-me-fernet-key" "$ROOT_DIR/.env" 2>/dev/null; then
  echo "NOTE: set a real ENCRYPTION_KEY in .env before storing Shopify/AI credentials:"
  echo '  python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
fi

# ── Backend venv ─────────────────────────────────────────────────────────────
cd "$ROOT_DIR/backend"
if [[ ! -d .venv ]]; then
  python3 -m venv .venv
  ./.venv/bin/pip install -q -r requirements.txt
fi

./.venv/bin/alembic upgrade head
./.venv/bin/python -m app.seed

# ── Frontend deps ────────────────────────────────────────────────────────────
cd "$ROOT_DIR/frontend"
[[ -d node_modules ]] || npm install --no-audit --no-fund

# ── Launch everything; Ctrl+C stops all ─────────────────────────────────────
cd "$ROOT_DIR"
PIDS=()
cleanup() {
  echo; echo "Stopping..."
  for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
  echo "App processes stopped. (Postgres/Redis keep running; stop them with:"
  echo "  brew services stop postgresql@16 && brew services stop redis)"
}
trap cleanup EXIT INT TERM

( cd backend && exec ./.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 ) &
PIDS+=($!)

( cd backend && exec ./.venv/bin/celery -A app.workers.celery_app worker \
    -Q imports,audits,duplicates,seo,handles,exports,images,default,generation,smart_worker,shopify_sync,shopify_updates \
    --concurrency=4 -n local@%h ) &
PIDS+=($!)

( cd backend && exec ./.venv/bin/celery -A app.workers.celery_app beat \
    -s "$STORAGE_DIR/celerybeat-schedule" ) &
PIDS+=($!)

( cd frontend && NEXT_PUBLIC_API_URL=http://localhost:8000 exec npm run dev ) &
PIDS+=($!)

echo
echo "─────────────────────────────────────────────"
echo "  Web:      http://localhost:3000"
echo "  API:      http://localhost:8000/api/docs"
echo "  Health:   http://localhost:8000/health"
echo "  Ctrl+C stops the app."
echo "─────────────────────────────────────────────"
wait
