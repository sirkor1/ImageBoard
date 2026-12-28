#!/bin/bash
# После инициализации принимаем TCP только по TLS и только для служебных ролей.
cat > "$PGDATA/pg_hba.conf" <<'EOF'
local all postgres peer
hostssl all ib_backup 127.0.0.1/32 scram-sha-256
hostssl all ib_backup ::1/128 scram-sha-256
host all ib_backup all reject
hostssl all +ib_clients all scram-sha-256
EOF
