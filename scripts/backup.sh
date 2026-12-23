#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
: "${POSTGRES_DB:?Set POSTGRES_DB}"
: "${POSTGRES_USER:?Set POSTGRES_USER}"
: "${POSTGRES_PASSWORD:?Set POSTGRES_PASSWORD}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
mkdir -p "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
export PGPASSWORD="$POSTGRES_PASSWORD"
docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$BACKUP_DIR/doven-$STAMP.dump"
unset PGPASSWORD
echo "Created $BACKUP_DIR/doven-$STAMP.dump"
echo "Back up the CREDENTIAL_ENCRYPTION_KEY and APP_SECRET_KEY separately in a secure secrets vault."
