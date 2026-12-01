#!/usr/bin/env bash
# Run on Bazzite with Hostless CLI already authorized.
# Prints NO secret values. Project/worker are fixed for the current deploy.
set -euo pipefail
PROJECT="${ARGUS_HOSTLESS_PROJECT:-6aeb0f74d4c8eaf43701029a}"
WORKER="${ARGUS_HOSTLESS_WORKER:-argus-collectors-v2}"
TARGET_SHA="${ARGUS_RELEASE_SHA:-fe08e6c4c0b9b6947b4689fd69a491069859047c}"
ROLLBACK_SHA="${ARGUS_ROLLBACK_SHA:-24aaacb}"

echo "== worker info (redacted fields only) =="
hostless info worker "$WORKER" --project "$PROJECT" --json | python3 -c 'import json,sys; d=json.load(sys.stdin); print({k:d.get(k) for k in d if k in ("id","name","status","replicas","updatedAt","createdAt","commit","source","image","branch","deployment") or k.endswith("Status")})'

echo "== env names =="
hostless env list --worker "$WORKER" --project "$PROJECT" --json

echo "== recent registry/startup log lines =="
hostless logs --worker "$WORKER" --project "$PROJECT" --limit 80 --json | python3 -c '
import json,sys
for line in sys.stdin:
    line=line.strip()
    if not line: continue
    try: o=json.loads(line)
    except Exception: continue
    msg=str(o.get("message") or o.get("log") or o)
    if any(x in msg for x in ("registry_load","startup_","archive_verified","drive_delivery","JSONBin","preflight","OOM","137")):
        print(json.dumps({"ts":o.get("timestamp") or o.get("at"), "msg":msg[:240]}, ensure_ascii=False))
'

# Prefer audited --reveal. If the API key lacks secrets:read, fall back to a
# local private file (never paste its contents into chat).
LOCAL_JSONBIN_ENV="${ARGUS_JSONBIN_ENV_FILE:-$HOME/.config/argus/jsonbin.env}"
REVEAL_JSON=$(mktemp)
ENV_FILE=$(mktemp)
trap 'rm -f "$REVEAL_JSON" "$ENV_FILE"' EXIT
LOADED_FROM=""
if hostless env list --worker "$WORKER" --project "$PROJECT" --reveal --json >"$REVEAL_JSON" 2>/tmp/hostless-reveal.err; then
  python3 - "$REVEAL_JSON" "$ENV_FILE" <<'PY'
import json, shlex, sys
src, dest = sys.argv[1], sys.argv[2]
raw = json.load(open(src, encoding='utf-8'))
items = raw if isinstance(raw, list) else raw.get('variables') or raw.get('env') or raw.get('items') or []
wanted = {
    'ARGUS_JSONBIN_BIN_ID',
    'ARGUS_JSONBIN_KEY',
    'ARGUS_JSONBIN_KEY_TYPE',
}
found = {}
for item in items:
    if not isinstance(item, dict):
        continue
    name = item.get('name') or item.get('key')
    if name not in wanted:
        continue
    value = item.get('value')
    if value in (None, '', '(hidden)', '(write-only)'):
        continue
    found[name] = str(value)
missing = sorted(wanted - set(found))
if missing:
    raise SystemExit('reveal missing usable values for: ' + ','.join(missing))
with open(dest, 'w', encoding='utf-8') as fh:
    for name, value in sorted(found.items()):
        fh.write(f'{name}={shlex.quote(value)}\n')
print('loaded_jsonbin_vars', len(found))
PY
  LOADED_FROM="hostless-reveal"
elif [[ -f "$LOCAL_JSONBIN_ENV" ]]; then
  echo "NOTE: --reveal unavailable; using $LOCAL_JSONBIN_ENV" >&2
  cp "$LOCAL_JSONBIN_ENV" "$ENV_FILE"
  LOADED_FROM="local-file"
elif [[ -n "${ARGUS_JSONBIN_KEY:-}" && -n "${ARGUS_JSONBIN_BIN_ID:-}" ]]; then
  echo "NOTE: --reveal unavailable; using already-exported ARGUS_JSONBIN_* in this shell" >&2
  LOADED_FROM="shell-env"
else
  echo "ERROR: cannot classify JSONBin credentials." >&2
  echo "  Hostless token lacks secrets:read (see /tmp/hostless-reveal.err)." >&2
  echo "  Create a private local file (chmod 600), never paste into chat:" >&2
  echo "    mkdir -p ~/.config/argus && cat > ~/.config/argus/jsonbin.env <<'EOF'" >&2
  echo "    ARGUS_JSONBIN_BIN_ID=6ae35fd2ac6210605a5c3f15" >&2
  echo "    ARGUS_JSONBIN_KEY_TYPE=access" >&2
  echo "    ARGUS_JSONBIN_KEY=PASTE_REAL_JSONBIN_ACCESS_KEY_HERE" >&2
  echo "    EOF" >&2
  echo "  Replace PASTE_REAL_... with the real Access Key from jsonbin.io (ASCII only)." >&2
  echo "  Then re-run this script. Or reconnect Hostless with secrets:read." >&2
  exit 1
fi

if [[ "$LOADED_FROM" != "shell-env" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi
echo "jsonbin_cred_source=$LOADED_FROM"

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
export PYTHONPATH="$ROOT/ops/collect:$ROOT/ops/drive:$ROOT/ops/local-storage:$ROOT/ops/hostless"
echo "== JSONBin classifier =="
python3 "$ROOT/ops/hostless/classify_jsonbin_registry.py"

echo
echo "If classifier ok=true: put the SAME key on the Hostless worker (dashboard → Environment),"
echo "  because this CLI token often lacks workers:write / rejects env set --worker:"
echo "    ARGUS_JSONBIN_BIN_ID=6ae35fd2ac6210605a5c3f15"
echo "    ARGUS_JSONBIN_KEY_TYPE=access"
echo "    ARGUS_JSONBIN_KEY=<same Access Key>"
echo "Optional: hostless auth logout && hostless auth login  # allow secrets:read + workers:write"
echo "After worker env update, wait ~60s for registry_load completed, or redeploy:"
echo "  hostless deploy --project $PROJECT --worker $WORKER --commit $TARGET_SHA --wait --timeout 1800 --json"
echo "Rollback fingerprint if needed: $ROLLBACK_SHA (only if still pullable)."
echo "Keep ONE writer: do not start a second replica; pause GitHub Drive writers first."
