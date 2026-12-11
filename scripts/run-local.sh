#!/usr/bin/env bash
set -euo pipefail
shield_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$shield_root"
(
  unset SHIELD_DB_PASSWORD APP_DB_PASSWORD WORKER_DB_PASSWORD ADMIN_DATABASE_URL DATABASE_URL WORKER_DATABASE_URL MEDIA_SIGNING_KEY SUPABASE_SECRET_KEY SUPABASE_SERVICE_ROLE_KEY
  npm --prefix frontend ci
  npm --prefix frontend run build
)
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
  .venv/bin/pip install -r backend/requirements.lock
fi
.venv/bin/python scripts/build_sw.py
if [[ ! -f .runtime/env ]]; then
  python3 scripts/init_env.py
fi
# Source without `set -a` so only explicitly passed variables reach each child process.
source .runtime/env
SHIELD_DB_PASSWORD="$SHIELD_DB_PASSWORD" docker compose -f infra/compose.yaml up -d --wait postgres
ADMIN_DATABASE_URL="$ADMIN_DATABASE_URL" APP_DB_PASSWORD="$APP_DB_PASSWORD" WORKER_DB_PASSWORD="$WORKER_DB_PASSWORD" .venv/bin/python scripts/setup.py --seed-demo
DATABASE_URL="$WORKER_DATABASE_URL" SHIELD_LOCAL_DEMO="${SHIELD_LOCAL_DEMO:-1}" .venv/bin/python -m backend.app.worker &
shield_worker_pid=$!
trap 'kill "$shield_worker_pid" 2>/dev/null || true' EXIT
DATABASE_URL="$DATABASE_URL" MEDIA_SIGNING_KEY="$MEDIA_SIGNING_KEY" SHIELD_LOCAL_DEMO="${SHIELD_LOCAL_DEMO:-1}" .venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port 4180 --no-access-log
