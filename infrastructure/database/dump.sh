#!/bin/bash
set -euo pipefail
test "$POSTGRES_DB" = "$1"
PGPASSWORD=$(cat /run/ib/backup)
export PGPASSWORD PGSSLMODE=require
exec pg_dump --lock-wait-timeout=60s -h 127.0.0.1 -U ib_backup -w -Fc -d "$POSTGRES_DB"
