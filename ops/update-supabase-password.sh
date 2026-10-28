#!/usr/bin/env bash
set -euo pipefail

secret_file="${ARGUSPRO_SECRET_FILE:-/opt/arguspro/secrets/arguspro.env}"

if [[ ! -r "$secret_file" || ! -w "$secret_file" ]]; then
  echo "Cannot read and write $secret_file" >&2
  exit 1
fi

read -r -s -p "New Supabase database password: " db_password
printf '\n'
if [[ -z "$db_password" ]]; then
  echo "Password must not be empty" >&2
  exit 1
fi

tmp_file="$(mktemp "${secret_file}.tmp.XXXXXX")"
cleanup() {
  if [[ -f "$tmp_file" ]]; then
    chmod 600 "$tmp_file" 2>/dev/null || true
    : >"$tmp_file"
    rm -f -- "$tmp_file"
  fi
}
trap cleanup EXIT

DB_PASSWORD="$db_password" python3 - "$secret_file" "$tmp_file" <<'PY'
import os
import pathlib
import sys
import urllib.parse

source = pathlib.Path(sys.argv[1])
target = pathlib.Path(sys.argv[2])
password = os.environ["DB_PASSWORD"]
lines = source.read_text().splitlines()
updated = []
found = False

for line in lines:
    if line.startswith("DATABASE_URL="):
        value = line.split("=", 1)[1]
        scheme, rest = value.split("://", 1)
        userinfo, host_and_path = rest.rsplit("@", 1)
        username, _old_password = userinfo.split(":", 1)
        encoded = urllib.parse.quote(password, safe="")
        line = f"DATABASE_URL={scheme}://{username}:{encoded}@{host_and_path}"
        found = True
    updated.append(line)

if not found:
    raise SystemExit("DATABASE_URL is missing")

target.write_text("\n".join(updated) + "\n")
PY

chmod 600 "$tmp_file"
mv -f -- "$tmp_file" "$secret_file"
trap - EXIT
echo "Supabase password updated without displaying it."
