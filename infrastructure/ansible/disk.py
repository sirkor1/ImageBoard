"""Минимум 20% от проектных 50 ГБ остаётся свободным даже на пике."""
import shutil
import sys


def check_space(free, peak):
    reserve = 10_000_000_000
    if peak <= 0 or free < peak + reserve:
        raise ValueError("Нужны оценка пика и резерв не менее 10 ГБ")
    return reserve


if __name__ == "__main__":
    print("Резерв, байт", check_space(shutil.disk_usage(sys.argv[1]).free, int(sys.argv[2])))
