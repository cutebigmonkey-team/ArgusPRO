#!/usr/bin/env bash
# Runs a .sql file against the configured Supabase database using a throwaway
# postgres:17-alpine container. Never prints DATABASE_URL or other secrets.
set -euo pipefail

secret_dir=/opt/arguspro/secrets
env_file="$secret_dir/arguspro.env"

if [[ $# -lt 1 ]]; then
    printf 'Usage: %s <script.sql> [psql args...]\n' "$0" >&2
    exit 1
fi
script="$1"; shift
if [[ ! -f "$script" ]]; then
    printf 'Missing script: %s\n' "$script" >&2
    exit 1
fi
if [[ ! -f "$env_file" ]]; then
    printf 'Missing %s\n' "$env_file" >&2
    exit 1
fi

database_url=$(grep -E '^DATABASE_URL=' "$env_file" | head -n1 | cut -d= -f2-)
if [[ -z "$database_url" ]]; then
    printf 'DATABASE_URL is empty in %s\n' "$env_file" >&2
    exit 1
fi

script_dir=$(cd "$(dirname "$script")" && pwd)
script_name=$(basename "$script")

exec docker run --rm -i \
    -v "$secret_dir/supabase-ca.crt:/secrets/supabase-ca.crt:ro" \
    -v "$script_dir:/scripts:ro" \
    -e PGCONNECT_TIMEOUT=10 \
    -e "PGSSLROOTCERT=/secrets/supabase-ca.crt" \
    -e "PGSSLMODE=verify-full" \
    -e "DATABASE_URL=$database_url" \
    postgres:17-alpine \
    sh -c 'exec psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "/scripts/'"$script_name"'" "$@"' _ "$@"
