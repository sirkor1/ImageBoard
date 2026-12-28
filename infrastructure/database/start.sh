#!/bin/bash
set -eu
for f in postgres roles.env exporter backup server.crt server.key; do
  install -o postgres -g postgres -m 0600 "/input/$f" "/run/ib/$f"
done
exec docker-entrypoint.sh postgres -c ssl=on -c ssl_cert_file=/run/ib/server.crt \
  -c ssl_key_file=/run/ib/server.key -c log_statement=none -c log_min_error_statement=panic \
  -c log_min_messages=panic -c log_parameter_max_length_on_error=0 -c temp_file_limit=1GB
