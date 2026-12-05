#!/usr/bin/env bash
# Runs once, on first start of an empty PostgreSQL volume (docker-entrypoint-initdb.d).
# Creates the least-privilege role the API and worker connect as. That role is
# NOT the table owner, so Row-Level Security policies always apply to it.
set -euo pipefail

: "${POSTGRES_APP_PASSWORD:?POSTGRES_APP_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v app_password="$POSTGRES_APP_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE teamwork_app LOGIN PASSWORD %L NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE',
              :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'teamwork_app')
\gexec
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SQL
