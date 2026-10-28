#!/usr/bin/env bash
set -euo pipefail

target=/opt/arguspro/secrets/cloudflared.token
secret_dir=${target%/*}
[[ -d "$secret_dir" ]] || { printf 'Secret directory is missing.\n' >&2; exit 1; }

printf 'Paste the NEW or ROTATED token for the protected VM test tunnel. Input is hidden.\n'
IFS= read -r -s -p 'Tunnel token: ' tunnel_token
printf '\n'

if [[ ${#tunnel_token} -lt 100 || "$tunnel_token" == *[[:space:]]* ]]; then
    printf 'Rejected: token shape is invalid.\n' >&2
    unset tunnel_token
    exit 1
fi

umask 077
temporary=$(mktemp "$secret_dir/.cloudflared.token.XXXXXX")
cleanup() {
    unset tunnel_token
    if [[ -n "${temporary:-}" && -e "$temporary" ]]; then rm -f -- "$temporary"; fi
}
trap cleanup EXIT INT TERM
printf '%s\n' "$tunnel_token" > "$temporary"
chmod 600 "$temporary"
mv -f -- "$temporary" "$target"
temporary=
unset tunnel_token
printf 'Tunnel token saved without printing it.\n'
