"""Постусловия Install. Сверяем живые службы, а не только файлы и код завершения Ansible."""
import json
import time
from urllib.request import urlopen

from inputs import require
from install import inspect
from operations import Blocked


def containers(node, project, expected):
    listing = inspect(node, "docker ps -a --filter label=com.docker.compose.project=" + project +
                      " --format '{{.Label \"com.docker.compose.service\"}} {{.State}} {{.ID}}'",
                      "docker_status")
    rows = [line.split() for line in listing.splitlines()]
    require(len(rows) == len(expected) and {r[0] for r in rows} == set(expected)
            and all(r[1] == "running" for r in rows), node.name + ":containers:" + project)
    return {service: container for service, _, container in rows}


def https(domain):
    try:
        url = f"https://{domain}/login"
        with urlopen(url, timeout=15) as result:
            require(result.status == 200 and result.url == url and b"<html" in result.read(4096),
                    "APP-01:https_login")
    except OSError:
        raise Blocked("APP-01:external_https") from None


def api_probe(app, port, route):
    script = ("from urllib.request import urlopen; "
              f"assert urlopen('http://127.0.0.1:{port}/health/{route}',"
              "timeout=10).read(64).strip()==b'Healthy'")
    for attempt in range(6):
        try:
            inspect(app, 'python3 -c "' + script + '"', route)
            return
        except Blocked as error:
            if attempt == 5 or str(error) != "APP-01:" + route:
                raise
            time.sleep(5)


def check(nodes, demo, data, peer, staging=False):
    app, db, mon = nodes
    project = demo["project"]
    for node in nodes:
        require(node.status() == "ready", node.name + ":access")
        containers(node, project + "-host", ["node", "containers"] + (["ib-telemetry"] if node is app else []))
    require(db.facts["telemetry"] == "stopped", "DB-01:log_forwarder")
    inspect(app, f"""test ! -e /run/imageboard-install
peers=$(wg show {app.inventory['all']['vars']['vpn_interface']} peers)
{'' if staging else '! '}printf '%s\\n' "$peers" | grep -Fxq '{peer}' || exit 1
nginx -t
systemctl is-active --quiet nginx
systemctl is-active --quiet certbot.timer""", "release_cleanup")
    current = inspect(app, "cat /srv/imageboard/staging/state/current.json", "release_state")
    require(json.loads(current) == data, "APP-01:wrong_version")
    for service, container in containers(app, project + "-app", ["api", "web"]).items():
        ref = inspect(app, "docker inspect -f '{{.Config.Image}}' " + container, "digest")
        require(ref == data["images"][service], "APP-01:wrong_image:" + service)
    for route in ("live", "ready"):
        api_probe(app, demo["api_port"], route)
    https(demo["domain"])
    database = containers(db, project + "-db", ["database", "exporter"])["database"]
    inspect(db, "systemctl is-active --quiet imageboard-dump.service\n"
            f"docker exec -u postgres {database} psql -d {demo['database']} -Atc "
            "\"select to_regclass('identity.accounts') is not null and exists "
            "(select from pg_stat_ssl join pg_stat_activity using(pid) "
            "where ssl and usename in ('imageboard_api','imageboard_api_b'))\" | grep -qx t", "postgres_tls")
    prometheus = containers(mon, project + "-mon",
                            ["prometheus", "loki", "collector", "blackbox", "grafana"])["prometheus"]
    grafana = f"http://{mon.config['ansible_host']}:3000/api/health"
    inspect(mon, 'python3 -c "import json,urllib.request; '
            f"assert json.load(urllib.request.urlopen('{grafana}', timeout=10))['database']=='ok'" + '"',
            "grafana_health")
    result = inspect(mon, """systemctl is-active --quiet imageboard-backup.timer
systemctl is-enabled --quiet imageboard-backup.timer
systemctl cat imageboard-backup.timer | grep -qx 'OnCalendar=\\*-\\*-\\* 02:00:00 UTC'
test -r /etc/imageboard-backup/pull
find /var/lib/imageboard-backup -name '*.dump.age' -type f -print -quit""", "backup_timer")
    check_targets(mon, prometheus)
    return "present" if result else "awaiting_first_night"


def check_targets(mon, prometheus):
    from signals import TARGETS as query
    # Дождаться очередного цикла опроса после запуска приложения.
    script = f"pid=$(docker inspect -f '{{{{.State.Pid}}}}' {prometheus})\n"
    script += "nsenter -t \"$pid\" -n python3 - <<'PY'\n" + query + "PY"
    for attempt in range(12):
        try:
            inspect(mon, script, "prometheus_targets")
            break
        except Blocked:
            if attempt == 11:
                raise
            time.sleep(5)
