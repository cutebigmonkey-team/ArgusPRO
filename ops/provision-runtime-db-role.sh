#!/usr/bin/env bash
set -euo pipefail

secret_dir=/opt/arguspro/secrets
admin_env="$secret_dir/arguspro.env"
runtime_env="$secret_dir/runtime.env"
repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
role_sql="$repo_dir/ops/runtime-db-role.sql"

if [[ ! -f "$admin_env" || ! -f "$secret_dir/supabase-ca.crt" ]]; then
    printf 'Missing existing Supabase runtime secrets.\n' >&2
    exit 1
fi

admin_url=$(grep -E '^DATABASE_URL=' "$admin_env" | head -n1 | cut -d= -f2-)
if [[ "$admin_url" != postgres://* && "$admin_url" != postgresql://* ]]; then
    printf 'Existing DATABASE_URL is not a PostgreSQL URL.\n' >&2
    exit 1
fi

scheme=${admin_url%%://*}
url_rest=${admin_url#*://}
credentials=${url_rest%%@*}
host_and_database=${url_rest#*@}
admin_user=${credentials%%:*}
project_ref=${admin_user#*.}
if [[ "$project_ref" == "$admin_user" || -z "$project_ref" ]]; then
    printf 'Could not derive Supavisor project reference from DATABASE_URL user.\n' >&2
    exit 1
fi

runtime_password=$(openssl rand -hex 32)
runtime_url="${scheme}://argus_runtime.${project_ref}:${runtime_password}@${host_and_database}"

umask 077
role_vars=$(mktemp "$secret_dir/.runtime-role.XXXXXX")
next_runtime=$(mktemp "$secret_dir/.runtime.env.XXXXXX")
cleanup() {
    unset admin_url runtime_password runtime_url credentials
    [[ -n "${role_vars:-}" && -e "$role_vars" ]] && rm -f -- "$role_vars"
    [[ -n "${next_runtime:-}" && -e "$next_runtime" ]] && rm -f -- "$next_runtime"
}
trap cleanup EXIT INT TERM

{
    printf 'DATABASE_URL=%s\n' "$admin_url"
    printf 'ARGUS_RUNTIME_DB_PASSWORD=%s\n' "$runtime_password"
} > "$role_vars"

docker run --rm -i \
    --env-file "$role_vars" \
    -v "$secret_dir/supabase-ca.crt:/secrets/supabase-ca.crt:ro" \
    -v "$role_sql:/scripts/runtime-db-role.sql:ro" \
    -e PGCONNECT_TIMEOUT=10 \
    -e PGSSLROOTCERT=/secrets/supabase-ca.crt \
    -e PGSSLMODE=verify-full \
    postgres:17-alpine \
    sh -c 'exec psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f /scripts/runtime-db-role.sql'

{
    printf 'DATABASE_URL=%s\n' "$runtime_url"
    grep -Ev '^(DATABASE_URL|DB_POOL_SIZE)=' "$admin_env"
    printf 'DB_POOL_SIZE=1\n'
} > "$next_runtime"
chmod 600 "$next_runtime"
mv -f -- "$next_runtime" "$runtime_env"
next_runtime=

printf 'Provisioned restricted argus_runtime role and %s without printing secrets.\n' "$runtime_env"
