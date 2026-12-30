"""Фиксированные проверки сети. Вход от вызывающего ограничен меткой синтетического события."""

AGENT = """
import json, time, urllib.request
resource = dict(attributes=[dict(key="service.name", value=dict(stringValue="ib-reconcile"))])
record = dict(timeUnixNano=str(time.time_ns()), body=dict(stringValue="%s"))
raw = dict(resourceLogs=[dict(resource=resource, scopeLogs=[dict(logRecords=[record])])])
req = urllib.request.Request("http://127.0.0.1:4318/v1/logs", json.dumps(raw).encode(),
                             {"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=10) as response:
    assert response.status == 200
"""

LOKI = """
import json, time, urllib.parse, urllib.request
query = urllib.parse.urlencode({"query": '{service_name="ib-reconcile"} |= "%s"'})
for _ in range(14):
    with urllib.request.urlopen("http://127.0.0.1:3100/loki/api/v1/query_range?"+query, timeout=5) as response:
        if json.load(response)["data"]["result"]:
            break
    time.sleep(2)
else:
    raise SystemExit(1)
"""

TARGETS = """from urllib.request import urlopen
import json
def values(name):
    with urlopen('http://127.0.0.1:9090/api/v1/query?query='+name,timeout=10) as r:
        return json.load(r)['data']['result']
for name, count in [('up',10), ('probe_success',2), ('pg_up',1)]:
    rows=values(name)
    assert len(rows)==count and all(x['value'][1]=='1' for x in rows)
assert values('http_server_request_duration_seconds_count')
"""
