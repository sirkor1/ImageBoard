"""Подготовка параметров MON без запуска нагрузки."""
import json
import re
import sys
from pathlib import Path

import yaml

from disk import check_space
from inventory import validate


def prepare(inventory, evidence):
    addresses = validate(inventory, evidence["target"])
    profile = inventory["all"]["vars"]["profiles"]["load-test"]
    expected = {"target": "load-test", "address": addresses["application"],
                "database": profile["database"], "volume": profile["db_volume"]}
    if (any(evidence[k] != value for k, value in expected.items())
            or evidence["backup_busy"] is not False
            or evidence["synthetic"] is not True or evidence["telemetry"] is not True
            or not re.fullmatch("[0-9a-f]{40}", evidence["sha"]) or type(evidence["seed"]) is not int):
        raise ValueError("Не подтверждена изоляция испытания")
    check_space(evidence["free"], evidence["peak"])
    # На MON учитываем весь бюджет приёмника, даже до первой копии.
    check_space(evidence["mon_free"], evidence["peak"] + 10_000_000_000)
    return {"LOAD_DOMAIN": profile["domain"], "LOAD_IP": addresses["application"],
            "LOAD_SEED": str(evidence["seed"]), "LOAD_SHA": evidence["sha"]}


def credible(generator_cpu, missed_samples):
    return 0 <= generator_cpu < 0.90 and missed_samples == 0


if __name__ == "__main__":
    inventory, evidence = map(Path, sys.argv[1:])
    for key, value in prepare(yaml.safe_load(inventory.read_text()), json.loads(evidence.read_text())).items():
        print(f"{key}={value}")
