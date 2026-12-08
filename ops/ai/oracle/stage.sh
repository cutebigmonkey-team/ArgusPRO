#!/usr/bin/env bash
set -euo pipefail
incoming=${1:-}
[[ "$EUID" == 0 && "$incoming" =~ ^/tmp/argus-excerpts\.[a-zA-Z0-9]{10}$ ]]
base=/opt/argus-typesafe
prepared="$base/9545f87162c09cfb04fc2a37621ed53220eefaa0"
release=1085bbffc313fd9204a30a783e54dcbd933371ee
previous="$base/excerpts-93177101bbe19034636183a79c80be2298181525"
target="$base/excerpts-$release"
root="$prepared/rootfs"
slice=argustypesafe.slice
roles=(preflight admission consumer)
modules=(ops/ai/live_consumer.py ops/ai/live_egress.py ops/ai/live_policy.py ops/drive/assessment_evidence.py)
fail() { echo "$*" >&2; exit 1; }
exec 9>/run/lock/argus-typesafe-install.lock
flock -x 9
[[ -f "$prepared/installed-v1" ]] || fail 'Oracle has no PREPARED release.'
for role in "${roles[@]}"; do
  unit="argus-typesafe-$role.service"
  fragment=$(systemctl show "$unit" -p FragmentPath --value)
  [[ "$(readlink -f "$fragment")" == "$prepared/units/$unit" ]] || fail "Different unit owner: $unit"
  [[ "$(systemctl show "$unit" -p RootDirectory --value)" == "$root" ]] || fail "Different runtime: $unit"
  link="/etc/systemd/system/$unit.d/60-argus-public-excerpts.conf"
  if [[ -e "$link" || -L "$link" ]]; then
    [[ -L "$link" ]] || fail "Conflicting configuration: $unit"
    current=$(readlink "$link")
    if [[ "$current" != "$target/$role.conf" ]]; then
      [[ "$current" == "$previous/$role.conf" && -f "$previous/$role.conf" ]] || fail "Unknown prior release: $unit"
      [[ "$(systemctl show "$unit" -p ActiveState --value)" == inactive &&
         "$(systemctl show "$unit" -p UnitFileState --value)" != enabled* ]] || fail "Prior release is in use: $unit"
    fi
  elif [[ "$(systemctl show "$unit" -p ActiveState --value)" != inactive || "$(systemctl show "$unit" -p UnitFileState --value)" == enabled* ]]; then
    fail "Existing service is running, enabled or failed. Inspect before updating: $unit"
  fi
done
(cd "$root/app" && sha256sum --check --status <<'OLD'
65f02ec28d0771bc49d349cd561fb678df01a8c2af39468697eb8637156d1760  ops/ai/live_consumer.py
1df612a31ece0f4db69c8c1a969a37cb54468769edbb95e10678d397f01fa633  ops/ai/live_egress.py
814cf818d3861f2597a3e773965f1451483541cf690b052fc417ecc2e70da06c  ops/ai/live_policy.py
8ef929112a4adf042f02c4a1f8b478525ac8d92e6e5885b540001b47afb30873  ops/drive/assessment_evidence.py
OLD
) || fail 'Prepared runtime differs from the original release.'
temp=$(mktemp -d "$base/.public-excerpts.XXXXXXXX")
trap 'rm -rf -- "$temp"' EXIT
for path in "${modules[@]}"; do install -D -m 0644 "$incoming/$path" "$temp/$path"; done
(cd "$temp" && sha256sum --check --status <<'NEW'
46a3f4d8cd38356d7849938e1e977db544cf8b42536eba10bf99f2443070e49f  ops/ai/live_consumer.py
9ce35e955262ebd612bdb36a10cb8e85de96d6b06cf4d36fb368044217d303ec  ops/ai/live_egress.py
5b190b90fae185f30ed7c02811d62cb4f6e6178356081bbe25c50d7539bccc96  ops/ai/live_policy.py
a7e4b28677099b62873c709411ad0a90c23801880d499bf41ec7227f0bb59314  ops/drive/assessment_evidence.py
NEW
) || fail 'New runtime source verification failed.'
mounts=()
for path in "${modules[@]}"; do mounts+=("$target/$path:/app/$path"); done
for role in "${roles[@]}"; do
  {
    echo '[Service]'
    printf 'BindReadOnlyPaths=%s\n' "${mounts[@]}"
    echo 'ExecStart='
    if [[ "$role" == preflight ]]; then
      # This service has only the two database/Drive environment files.
      echo "ExecStartPre=/usr/bin/env /usr/local/bin/python -EB -c \"import sys; sys.path.insert(0,'/app/ops/ai'); import live_consumer as c; sys.exit(0 if c.sealed_configuration()[1].get('automatic_public_excerpts') == c.AUTO_FORMAT else 21)\""
      echo 'ExecStart=/usr/bin/env /usr/local/bin/python -EBu /app/ops/ai/preflight_gate.py'
    else
      runner=$role
      [[ "$role" != consumer ]] || runner=consumer-recurring
      echo "ExecStart=/usr/bin/env /usr/local/bin/python -EBu /app/ops/ai/runtime_entrypoint.py $runner"
    fi
  } > "$temp/$role.conf"
done
chmod 0755 "$temp"
if [[ -e "$target" ]]; then
  diff -qr "$temp" "$target" >/dev/null || fail 'Different files are already installed under this release.'
else
  mv -T "$temp" "$target"
fi
systemctl start "$slice"
cg=$(systemctl show "$slice" -p ControlGroup --value)
[[ "$cg" == */"$slice" && "$(cat "/sys/fs/cgroup$cg/memory.max")" == 268435456 ]] || fail 'Shared 256 MiB limit unconfirmed.'
systemd-run --quiet --wait --pipe --collect --slice="$slice" \
  -p "RootDirectory=$root" -p "BindReadOnlyPaths=${mounts[*]}" -p DynamicUser=yes \
  -p PrivateNetwork=yes -p PrivateDevices=yes -p NoNewPrivileges=yes -p ProtectSystem=strict \
  /usr/bin/env /usr/local/bin/python -EB -c "import sys; sys.path.insert(0,'/app/ops/ai'); import live_admission_runner, live_consumer; assert live_consumer.AUTO_FORMAT == 'argus-clean-public-excerpts-v1'"
for role in "${roles[@]}"; do
  unit="argus-typesafe-$role.service"
  directory="/etc/systemd/system/$unit.d"
  [[ -d "$directory" ]] || install -d -m 0755 "$directory"
  link="$directory/60-argus-public-excerpts.conf"
  if [[ ! -L "$link" || "$(readlink "$link")" != "$target/$role.conf" ]]; then
    # The private directory and the unit drop-in are on the same filesystem.
    pending=$(mktemp -d "$directory/.argus.XXXXXXXX")
    ln -s "$target/$role.conf" "$pending/role.conf"
    mv -Tf "$pending/role.conf" "$link"
    rmdir "$pending"
  fi
done
systemctl daemon-reload
for role in "${roles[@]}"; do
  unit="argus-typesafe-$role.service"
  effective=$(systemctl show "$unit" -p BindReadOnlyPaths --value)
  for mount in "${mounts[@]}"; do [[ " $effective " == *" $mount"* ]] || fail "Release mount missing in $unit"; done
done
echo "UPDATED $release. Offline import passed under the shared 256 MiB limit."
