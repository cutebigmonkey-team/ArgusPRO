#!/bin/sh
set -eu
python -u /validation/full_cycle.py seed
sequence='collect:73 stage:74 lost_head:75 lost_sql_ack:76 recover_replay:0 post_compaction_restart:0'
for phase_code in $sequence; do
  phase=${phase_code%:*}
  expected=${phase_code#*:}
  code=0
  python -u /validation/full_cycle.py "$phase" || code=$?
  python -u /validation/full_cycle.py resources
  if [ "$code" -ne "$expected" ]; then
    echo "Integration phase $phase returned $code, expected $expected" >&2
    exit 1
  fi
done
python -u /validation/full_cycle.py verify
