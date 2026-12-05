#!/usr/bin/env bash
# Restore a dump into the running stack's database (REPLACES current data).
#
#   ./scripts/restore.sh backups/teamwork-20261205-120000.dump[.gpg]
#
# Stops api/worker during the restore so nothing writes concurrently.
set -euo pipefail
cd "$(dirname "$0")/.."
FILE="${1:?usage: restore.sh <dump file>}"
[ -f "$FILE" ] || { echo "no such file: $FILE" >&2; exit 1; }

set -a; [ -f .env ] && . ./.env; set +a
DB="${POSTGRES_DB:-teamwork}"
ADMIN="${POSTGRES_ADMIN_USER:-teamwork_admin}"

read -r -p "This replaces ALL data in database '$DB'. Type 'restore' to continue: " ok
[ "$ok" = "restore" ] || { echo "aborted"; exit 1; }

SRC="$FILE"
if [[ "$FILE" == *.gpg ]]; then
  SRC="$(mktemp)"; trap 'rm -f "$SRC"' EXIT
  gpg --batch --decrypt --output "$SRC" "$FILE"
fi

docker compose stop api worker
docker compose exec -T db pg_restore -U "$ADMIN" -d "$DB" --clean --if-exists --no-owner --exit-on-error < "$SRC"
# Ownership/grants for the least-privilege role are re-applied by the migrations.
docker compose run --rm migrate
docker compose start api worker
echo "restore complete"
