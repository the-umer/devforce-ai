#!/bin/sh
# Runs a command next to a throwaway PostgreSQL that only this container can reach.
set -eu
PGDATA=/tmp/pgdata
initdb -D "$PGDATA" -U sandbox --auth=trust --no-sync >/tmp/initdb.log 2>&1 || { cat /tmp/initdb.log >&2; exit 70; }
pg_ctl -D "$PGDATA" -w -t 30 -l /tmp/postgres.log \
  -o "-c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp -c fsync=off -c shared_buffers=32MB" start >/dev/null \
  || { cat /tmp/postgres.log >&2; exit 70; }
createdb -h 127.0.0.1 -U sandbox app
export DATABASE_URL="postgresql+psycopg://sandbox@127.0.0.1:5432/app"
export TEST_DATABASE_URL="$DATABASE_URL"
set +e
"$@"
code=$?
pg_ctl -D "$PGDATA" -m immediate stop >/dev/null 2>&1
exit $code
