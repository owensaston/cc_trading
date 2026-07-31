#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${QUANT_APP_DB_USER:-}" || -z "${QUANT_APP_DB_PASSWORD:-}" ]]; then
  echo "QUANT_APP_DB_USER and QUANT_APP_DB_PASSWORD are required" >&2
  exit 1
fi

psql --set=ON_ERROR_STOP=1 \
  --username "${POSTGRES_USER}" \
  --dbname "${POSTGRES_DB}" \
  --set=app_user="${QUANT_APP_DB_USER}" \
  --set=app_password="${QUANT_APP_DB_PASSWORD}" \
  --set=db_name="${POSTGRES_DB}" <<-'SQL'
CREATE ROLE :"app_user" LOGIN PASSWORD :'app_password';
GRANT CONNECT ON DATABASE :"db_name" TO :"app_user";
GRANT USAGE, CREATE ON SCHEMA public TO :"app_user";
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_user";
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO :"app_user";
SQL
