#!/usr/bin/env bash
set -euo pipefail

source_file=/home/arguspro/ArgusPRO/supabase-ca.crt
target=/opt/arguspro/secrets/arguspro.env
secret_dir=${target%/*}
[[ -r "$source_file" ]] || { printf 'Misplaced URL file is missing.\n' >&2; exit 1; }

database_url=$(tr -d '\r\n' < "$source_file")
[[ "$database_url" == postgres://* || "$database_url" == postgresql://* ]] || {
    printf 'Source is not a PostgreSQL URL.\n' >&2; unset database_url; exit 1;
}
scheme=${database_url%%://*}://
remainder=${database_url#*://}
host_path=${remainder##*@}
userinfo=${remainder%"@$host_path"}
case "$host_path" in
    *pooler.supabase.com:6543/*)
        host=${host_path%%:6543/*}; suffix=${host_path#*:6543/}
        database_url="${scheme}${userinfo}@${host}:5432/${suffix}"
        ;;
    *pooler.supabase.com:5432/*) ;;
    db.*.supabase.co:6543/*)
        host=${host_path%%:6543/*}; suffix=${host_path#*:6543/}
        database_url="${scheme}${userinfo}@${host}:5432/${suffix}"
        ;;
    db.*.supabase.co:5432/*) ;;
    *) printf 'Source is not a recognized Supabase pooler URL.\n' >&2; unset database_url; exit 1 ;;
esac
unset scheme remainder host_path userinfo host suffix

umask 077
temporary=$(mktemp "$secret_dir/.arguspro.env.XXXXXX")
trap 'unset database_url; rm -f -- "${temporary:-}"' EXIT INT TERM
{
    printf 'DATABASE_URL=%s\n' "$database_url"
    printf '%s\n' 'DB_POOL_SIZE=3' 'DB_CONNECT_TIMEOUT=10' 'DB_SSLMODE=verify-full'
    printf '%s\n' 'SUPABASE_CA_CERT_PATH=/run/secrets/supabase-ca.crt'
    printf '%s\n' 'ARGUS_DATA_MODE=supabase' 'ARGUS_COLLECTOR_MODE=shadow'
} > "$temporary"
chmod 600 "$temporary"
mv -f -- "$temporary" "$target"
temporary=
unset database_url
printf 'Imported Supabase URL as Session Pooler configuration without printing it.\n'
