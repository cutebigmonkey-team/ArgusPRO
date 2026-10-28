#!/usr/bin/env bash
set -euo pipefail

old_env=/home/arguspro/ArgusOLDversion/Argusold-master/.env
secret_dir=/opt/arguspro/secrets
target="$secret_dir/arguspro.env"

[[ -r "$old_env" ]] || { printf 'Old environment file is not readable.\n' >&2; exit 1; }
[[ -d "$secret_dir" ]] || { printf 'Secret directory is missing.\n' >&2; exit 1; }

sync_url=
fallback_url=
while IFS= read -r line || [[ -n "$line" ]]; do
    line=${line%$'\r'}
    case "$line" in
        SYNC_DATABASE_URL=*) sync_url=${line#SYNC_DATABASE_URL=} ;;
        DATABASE_URL=*) fallback_url=${line#DATABASE_URL=} ;;
    esac
done < "$old_env"

database_url=${sync_url:-$fallback_url}
unset sync_url fallback_url
[[ "$database_url" == postgres://* || "$database_url" == postgresql://* ]] || {
    printf 'Old PostgreSQL URL is missing or invalid.\n' >&2; unset database_url; exit 1;
}
[[ "$database_url" != *localhost* && "$database_url" != *127.0.0.1* ]] || {
    printf 'Refusing to migrate a local PostgreSQL URL.\n' >&2; unset database_url; exit 1;
}

# Split at the last @ so an encoded/userinfo section is never mistaken for the host.
scheme=${database_url%%://*}://
remainder=${database_url#*://}
host_path=${remainder##*@}
userinfo=${remainder%"@$host_path"}
case "$host_path" in
    *:6543/*)
        host=${host_path%%:6543/*}
        suffix=${host_path#*:6543/}
        database_url="${scheme}${userinfo}@${host}:5432/${suffix}"
        ;;
    *:5432/*) ;;
    *) printf 'Old URL is not an explicit Supabase pooler port 5432/6543.\n' >&2; unset database_url; exit 1 ;;
esac
unset scheme remainder host_path userinfo host suffix

[[ "$database_url" == *pooler.supabase.com:5432/* ]] || {
    printf 'Refusing an unrecognized/non-session Supabase endpoint.\n' >&2; unset database_url; exit 1;
}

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
printf 'Migrated old Supabase credentials to Session Pooler configuration without printing them.\n'
