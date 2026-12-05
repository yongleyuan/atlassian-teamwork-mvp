#!/usr/bin/env bash
# Restore drill (report §10.6 / §10.8): prove a backup restores into a NEW, empty volume
# without touching the live stack, then compare row counts with production.
#
#   ./scripts/restore-drill.sh backups/teamwork-YYYYmmdd-HHMMSS.dump
set -euo pipefail
cd "$(dirname "$0")/.."
FILE="${1:?usage: restore-drill.sh <dump file>}"
set -a; [ -f .env ] && . ./.env; set +a
DB="${POSTGRES_DB:-teamwork}"
ADMIN="${POSTGRES_ADMIN_USER:-teamwork_admin}"
NAME="tg-restore-drill-$$"

cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; docker volume rm "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker volume create "$NAME" >/dev/null
docker run -d --name "$NAME" -e POSTGRES_PASSWORD=drill -e POSTGRES_DB="$DB" \
  -v "$NAME":/var/lib/postgresql/data pgvector/pgvector:pg16 >/dev/null
until docker exec "$NAME" pg_isready -U postgres -d "$DB" >/dev/null 2>&1; do sleep 1; done
sleep 2

started=$(date +%s)
docker exec -i "$NAME" pg_restore -U postgres -d "$DB" --no-owner --no-privileges --exit-on-error < "$FILE"
elapsed=$(( $(date +%s) - started ))

COUNTS="SELECT 'users',count(*) FROM users UNION ALL SELECT 'entities',count(*) FROM entities
UNION ALL SELECT 'relationships',count(*) FROM relationships UNION ALL SELECT 'document_chunks',count(*) FROM document_chunks
UNION ALL SELECT 'oauth_connections',count(*) FROM oauth_connections ORDER BY 1;"

echo "== restored copy (restore took ${elapsed}s) =="
docker exec "$NAME" psql -U postgres -d "$DB" -At -c "$COUNTS" | tee /tmp/tg-drill-restored.txt
echo "== live database =="
docker compose exec -T db psql -U "$ADMIN" -d "$DB" -At -c "$COUNTS" | tee /tmp/tg-drill-live.txt

if diff -q /tmp/tg-drill-restored.txt /tmp/tg-drill-live.txt >/dev/null; then
  echo "RESTORE DRILL PASSED: counts match (RTO for this size: ~${elapsed}s)"
else
  echo "Counts differ — expected if data changed after the backup was taken; review above."
fi
