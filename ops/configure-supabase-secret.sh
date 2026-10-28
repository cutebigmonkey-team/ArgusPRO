#!/usr/bin/env bash
set -euo pipefail

secret_dir=/opt/arguspro/secrets
target="$secret_dir/arguspro.env"

if [[ ! -d "$secret_dir" ]]; then
    printf 'Missing %s; run sudo ./ops/provision-secrets.sh first.\n' "$secret_dir" >&2
    exit 1
fi

printf 'Paste DATABASE_URL from Supabase Session Pooler port 5432. Input is hidden.\n'
IFS= read -r -s -p 'DATABASE_URL: ' database_url
printf '\n'

if [[ "$database_url" != postgres://* && "$database_url" != postgresql://* ]]; then
    printf 'Rejected: value must start with postgres:// or postgresql://.\n' >&2
    unset database_url
    exit 1
fi
if [[ "$database_url" == *:6543/* || "$database_url" == *:6543\?* ]]; then
    printf 'Rejected: transaction pooler port 6543 is not allowed. Use Session Pooler 5432.\n' >&2
    unset database_url
    exit 1
fi
if [[ "$database_url" != *:5432/* && "$database_url" != *:5432\?* ]]; then
    printf 'Rejected: expected explicit port 5432.\n' >&2
    unset database_url
    exit 1
fi

umask 077
temporary=$(mktemp "$secret_dir/.arguspro.env.XXXXXX")
cleanup() {
    unset database_url
    if [[ -n "${temporary:-}" && -e "$temporary" ]]; then rm -f -- "$temporary"; fi
}
trap cleanup EXIT INT TERM

{
    printf 'DATABASE_URL=%s\n' "$database_url"
    printf '%s\n' 'DB_POOL_SIZE=3'
    printf '%s\n' 'DB_CONNECT_TIMEOUT=10'
    printf '%s\n' 'DB_SSLMODE=verify-full'
    printf '%s\n' 'SUPABASE_CA_CERT_PATH=/run/secrets/supabase-ca.crt'
    printf '%s\n' 'ARGUS_DATA_MODE=supabase'
    printf '%s\n' 'ARGUS_COLLECTOR_MODE=shadow'
} > "$temporary"

chmod 600 "$temporary"
mv -f -- "$temporary" "$target"
temporary=
unset database_url
printf 'Saved %s with mode 600. Secret value was not printed.\n' "$target"
