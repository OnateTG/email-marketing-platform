#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
FILE="${1:?Usage: scripts/restore.sh backups/file.dump}"
[[ -f "$FILE" ]] || { echo "Backup file not found: $FILE" >&2; exit 1; }
: "${POSTGRES_DB:?Set POSTGRES_DB}"
: "${POSTGRES_USER:?Set POSTGRES_USER}"
: "${POSTGRES_PASSWORD:?Set POSTGRES_PASSWORD}"
read -r -p "This replaces all data in $POSTGRES_DB. Type RESTORE to continue: " CONFIRM
[[ "$CONFIRM" == RESTORE ]] || { echo "Cancelled"; exit 1; }
export PGPASSWORD="$POSTGRES_PASSWORD"
docker compose exec -T postgres pg_restore --clean --if-exists --no-owner -U "$POSTGRES_USER" -d "$POSTGRES_DB" < "$FILE"
unset PGPASSWORD
echo "Restore completed. Verify the encryption and signing keys before starting sending workers."
