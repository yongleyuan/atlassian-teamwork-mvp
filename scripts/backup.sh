#!/usr/bin/env bash
# Create a PostgreSQL custom-format dump of the running stack (report §10.6).
#
#   ./scripts/backup.sh                       → backups/teamwork-YYYYmmdd-HHMMSS.dump
#   BACKUP_GPG_RECIPIENT=you@example.com ./scripts/backup.sh   → …dump.gpg (encrypted)
#
# Dumps contain user data and ENCRYPTED provider tokens. Store them encrypted and
# away from the machine that holds TOKEN_ENCRYPTION_KEY (keys and backups must be separate).
set -euo pipefail
cd "$(dirname "$0")/.."

set -a; [ -f .env ] && . ./.env; set +a
DB="${POSTGRES_DB:-teamwork}"
ADMIN="${POSTGRES_ADMIN_USER:-teamwork_admin}"
mkdir -p backups
chmod 700 backups
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="backups/teamwork-${STAMP}.dump"

docker compose exec -T db pg_dump -U "$ADMIN" -d "$DB" --format=custom --no-owner > "$OUT"
SIZE=$(wc -c < "$OUT" | tr -d ' ')
[ "$SIZE" -gt 0 ] || { echo "backup is empty" >&2; rm -f "$OUT"; exit 1; }

if [ -n "${BACKUP_GPG_RECIPIENT:-}" ]; then
  gpg --batch --yes --encrypt --recipient "$BACKUP_GPG_RECIPIENT" --output "$OUT.gpg" "$OUT"
  rm -f "$OUT"
  OUT="$OUT.gpg"
fi
chmod 600 "$OUT"
echo "backup written: $OUT ($SIZE bytes before encryption)"
