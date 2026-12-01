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

ENV_FILE=$(mktemp)
trap 'rm -f "$ENV_FILE"' EXIT
hostless env pull --worker "$WORKER" --project "$PROJECT" --output "$ENV_FILE"
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
export PYTHONPATH="$ROOT/ops/collect:$ROOT/ops/drive:$ROOT/ops/local-storage:$ROOT/ops/hostless"
echo "== JSONBin classifier =="
python3 "$ROOT/ops/hostless/classify_jsonbin_registry.py"

echo
echo "If classifier ok=true: deploy recovery tip $TARGET_SHA (contains OOM fix; bound branch recovery/hostless-minimal-oom)."
echo "Confirm branch contains SHA, then:"
echo "  hostless deploy --project $PROJECT --worker $WORKER --commit $TARGET_SHA --wait --timeout 1800 --json"
echo "Rollback fingerprint if needed: $ROLLBACK_SHA (only if still pullable)."
echo "Keep ONE writer: do not start a second replica; pause GitHub Drive writers first."
