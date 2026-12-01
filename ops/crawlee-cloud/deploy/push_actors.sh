#!/usr/bin/env bash
# Push ARGUS public Actors to an already-running Crawlee Cloud instance.
# Does NOT create paid infrastructure. Requires crc CLI + token from the operator.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
: "${ARGUS_CRAWLEE_CLOUD_BASE_URL:?Set ARGUS_CRAWLEE_CLOUD_BASE_URL=https://<host>/v2}"
: "${ARGUS_CRAWLEE_CLOUD_TOKEN:?Set ARGUS_CRAWLEE_CLOUD_TOKEN}"

if ! command -v crc >/dev/null 2>&1 && ! command -v npx >/dev/null 2>&1; then
  echo "Install @crawlee-cloud/cli (crc) or npx before pushing Actors." >&2
  exit 2
fi

export APIFY_API_BASE_URL="${ARGUS_CRAWLEE_CLOUD_BASE_URL%/}"
export APIFY_TOKEN="$ARGUS_CRAWLEE_CLOUD_TOKEN"

push_one() {
  local platform="$1"
  local dir="$ROOT/actors/$platform"
  echo "Pushing argus-${platform}-public from $dir"
  if command -v crc >/dev/null 2>&1; then
    (cd "$dir" && crc push --wait)
  else
    (cd "$dir" && npx --yes @crawlee-cloud/cli push --wait)
  fi
}

for platform in facebook instagram threads tiktok x vk ok; do
  push_one "$platform"
done

cat <<EOF
Set Hostless / validator Actor ids after push, for example:
  ARGUS_CLOUD_ACTOR_FACEBOOK=<username>~argus-facebook-public
  ARGUS_CLOUD_ACTOR_INSTAGRAM=<username>~argus-instagram-public
  ARGUS_CLOUD_ACTOR_THREADS=<username>~argus-threads-public
  ARGUS_CLOUD_ACTOR_TIKTOK=<username>~argus-tiktok-public
  ARGUS_CLOUD_ACTOR_X=<username>~argus-x-public
  ARGUS_CLOUD_ACTOR_VK=<username>~argus-vk-public
  ARGUS_CLOUD_ACTOR_OK=<username>~argus-ok-public
EOF
