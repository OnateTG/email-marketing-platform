#!/bin/sh
# Single-container start for free hosting: migrations, queue recovery, background worker, then the web app.
set -e
alembic upgrade head
python -m app.workers.recover || true
( while true; do
    rq worker campaigns --url "$REDIS_URL" --with-scheduler --worker-ttl 60 || true
    echo "worker exited; restarting in 3s"; sleep 3
  done ) &
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-10000}"
