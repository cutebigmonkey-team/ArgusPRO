#!/bin/sh
set -eu

secret_dir=/opt/arguspro/secrets
owner=arguspro
group=arguspro

install -d -m 700 -o "$owner" -g "$group" "$secret_dir"
for name in arguspro.env supabase-ca.crt cloudflared.token; do
    path="$secret_dir/$name"
    if [ ! -e "$path" ]; then
        install -m 600 -o "$owner" -g "$group" /dev/null "$path"
    fi
    chown "$owner:$group" "$path"
    chmod 600 "$path"
done

printf '%s\n' "Secret placeholders are ready in $secret_dir."
printf '%s\n' "Populate them directly on the VM; never paste their contents into chat."
