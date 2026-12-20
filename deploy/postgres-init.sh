#!/usr/bin/env bash
set -euo pipefail

# Only the bootstrap process uses the database superuser. Application connections use app.
psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set=ON_ERROR_STOP=1 \
  --set=app_password="$APP_DATABASE_PASSWORD" <<'SQL'
BEGIN;
SELECT format('CREATE ROLE app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app')
\gexec
GRANT CONNECT ON DATABASE app TO app;
GRANT USAGE, CREATE ON SCHEMA public TO app;
COMMIT;
SQL
