#!/bin/sh
set -eu
pg_bin=$(pg_config --bindir)
pg_root=$(mktemp -d /tmp/argus-full-cycle-pg.XXXXXX)
chown postgres:postgres "$pg_root"
trap 'runuser -u postgres -- "$pg_bin/pg_ctl" -D "$pg_root/data" -m immediate stop >/dev/null 2>&1 || true' EXIT
runuser -u postgres -- "$pg_bin/initdb" -D "$pg_root/data" -A trust --no-locale --encoding=UTF8 >/dev/null
runuser -u postgres -- "$pg_bin/pg_ctl" -D "$pg_root/data" -l "$pg_root/server.log" -o "-h 127.0.0.1 -F -c shared_buffers=16MB -c max_connections=10" -w start >/dev/null
runuser -u postgres -- "$pg_bin/createdb" -h 127.0.0.1 argus_comments_test
runuser -u collector -- sh /validation/phases.sh
