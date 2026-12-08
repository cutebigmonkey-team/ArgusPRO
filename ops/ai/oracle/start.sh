#!/usr/bin/env bash
# Remote operations, invoked by the Bazzite launcher over pinned SSH.
set -euo pipefail
release=9545f87162c09cfb04fc2a37621ed53220eefaa0
[[ "$EUID" == 0 ]]
base=/opt/argus-typesafe
dest=$base/$release
slice=argustypesafe.slice
prefix=argus-typesafe
pre=$prefix-preflight.service
adm=$prefix-admission.service
con=$prefix-consumer.service
exec 9>/run/lock/argus-typesafe-install.lock
flock -x 9

verify_limits() {
  local cg file limit
  systemctl start "$slice"
  cg=$(systemctl show -p ControlGroup --value "$slice")
  [[ "$cg" == */"$slice" ]]
  for file in "/sys/fs/cgroup$cg/memory.max" "/sys/fs/cgroup/memory$cg/memory.limit_in_bytes"; do
    if [[ -r "$file" ]]; then
      read -r limit < "$file"
      if [[ "$limit" == 268435456 ]]; then return 0; fi
    fi
  done
  echo 'Kernel did not confirm the shared 256 MiB memory ceiling.' >&2; return 1
}

test -f "$dest/installed-v1" || { echo 'Run prepare first.' >&2; exit 1; }
python3 -IB "$dest/config_check.py"
verify_limits
if systemctl is-active --quiet "$adm" && systemctl is-active --quiet "$con"; then
  echo 'Both services are already running.'; exit 0
fi
if systemctl is-active --quiet "$adm" || systemctl is-active --quiet "$con"; then
  echo 'One service is already running. Inspect status before another activation.' >&2; exit 1
fi
systemctl stop "$pre"
if ! systemctl start "$pre"; then
  journalctl -u "$pre" -o cat -n 25 --no-pager | grep '^TypeSafe preflight: [a-z_]*$' || true
  echo 'Read-only recurring preflight failed. No workers started.' >&2
  exit 1
fi
# Do not configure boot activation until both workers finish a real first poll.
cleanup_start() { systemctl stop "$adm" "$con" "$pre" || true; }
trap cleanup_start EXIT
systemctl start "$con" "$adm"
a_id=$(systemctl show -p InvocationID --value "$adm")
c_id=$(systemctl show -p InvocationID --value "$con")
[[ "$a_id" =~ ^[0-9a-f]{32}$ && "$c_id" =~ ^[0-9a-f]{32}$ ]]
for ((n=0; n<60; n++)); do
  systemctl is-active --quiet "$adm"
  systemctl is-active --quiet "$con"
  if journalctl "_SYSTEMD_INVOCATION_ID=$a_id" -o cat --no-pager | grep -E '"status":"(committed|up_to_date)"' >/dev/null &&
     journalctl "_SYSTEMD_INVOCATION_ID=$c_id" -o cat --no-pager | grep -E '"status":"(completed|excerpt_requires_review|no_eligible_job|recurring_budget_wait)"' >/dev/null; then
    systemctl enable "$dest/units/$con" "$dest/units/$adm"
    trap - EXIT
    echo 'STARTED. Both workers completed a poll; boot activation enabled.'
    exit 0
  fi
  sleep 2
done
echo 'First production polls were not confirmed. Stopping both workers.' >&2
exit 1
