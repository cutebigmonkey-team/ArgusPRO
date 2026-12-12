#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
: "${APIFY_TOKEN:=${ARGUS_SOURCE_ACTOR_TOKEN:-${ARGUS_APIFY_TOKEN:-}}}"
if [[ -z "${APIFY_TOKEN}" ]]; then
  echo "Set ARGUS_SOURCE_ACTOR_TOKEN (Apify Creator token)" >&2
  exit 2
fi
export APIFY_TOKEN
if ! command -v apify >/dev/null 2>&1; then
  npx --yes apify-cli@latest --version >/dev/null
  APIFY=(npx --yes apify-cli@latest)
else
  APIFY=(apify)
fi
for platform in facebook instagram threads tiktok x vk ok; do
  echo "Pushing argus-${platform}-public to Apify Creator"
  (cd "$ROOT/$platform" && "${APIFY[@]}" push --no-prompt)
done
echo "Set ARGUS_CLOUD_ACTOR_* to the pushed username~argus-<platform>-public ids."
