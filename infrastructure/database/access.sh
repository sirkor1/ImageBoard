#!/bin/bash
# После инициализации принимаем TCP только по TLS и только для служебных ролей.
cat > "$PGDATA/pg_hba.conf" <<'EOF'
local all postgres peer
hostssl all +ib_clients all scram-sha-256
EOF
