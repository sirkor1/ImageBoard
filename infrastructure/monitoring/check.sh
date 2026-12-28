#!/bin/sh
set -eu
cd "$(dirname "$0")"
export AGENT_REVISION=test PROMETHEUS_REVISION=test GRAFANA_REVISION=test COLLECTOR_REVISION=test
export BLACKBOX_REVISION=test LOKI_REVISION=test SCRAPE_NETWORK=trial-metrics
export MON_IP=10.10.0.30 HOST_IP=10.10.0.10 SOURCE_NETWORK=trial EVENT_DIR=/tmp
export EVENT_FILE=ib-demo.log DEPLOYMENT_ENVIRONMENT=demo
docker compose -f compose.yml config --quiet
docker compose -f host.yml --profile forward config --quiet
docker run --rm --network none -v "$PWD/loki.yml:/cfg.yml:ro" grafana/loki:3.5.3 -config.file=/cfg.yml -verify-config
for file in agent collector; do
  docker run --rm --network none -e MON_IP -e EVENT_FILE -e DEPLOYMENT_ENVIRONMENT -v "$PWD/$file.yml:/cfg.yml:ro" otel/opentelemetry-collector-contrib:0.132.0 validate --config=/cfg.yml
done
docker run --rm --network none -v "$PWD:/cfg:ro" -w /cfg --entrypoint /bin/promtool prom/prometheus:v3.5.0 test rules rules.test.yml
docker run --rm --network none -v "$PWD/blackbox.yml:/etc/blackbox.yml:ro" prom/blackbox-exporter:v0.27.0 --config.file=/etc/blackbox.yml --config.check
