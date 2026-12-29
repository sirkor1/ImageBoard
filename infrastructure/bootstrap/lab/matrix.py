"""Обезличенные свидетельства. Наблюдение не зависит от отчёта контроллера."""


def compare(before, after, replaced=None):
    assert before and before.keys() == after.keys(), "Неполный набор узлов"
    changed = []
    for node, previous in before.items():
        current = after[node]
        services = previous["services"]
        assert services and services.keys() == current["services"].keys(), node
        if node == replaced:
            assert all(old[0] != current["services"][name][0] for name, old in services.items()), node
            continue
        assert previous["volumes"] == current["volumes"], node
        for service, old in services.items():
            new = current["services"][service]
            if new != old:
                changed.append(node + "/" + service)
    return sorted(changed)


def clean(report):
    result = {k: report[k] for k in ("mode", "target", "stage", "result", "reason", "resume",
                                      "rpo_seconds", "rto_seconds", "backup", "archives", "version")
              if k in report}
    if "changes" in report:
        result["changes"] = [
            "/".join(c[k] for k in ("node", "service", "action")) if isinstance(c, dict) else c
            for c in report["changes"]]
    return result
