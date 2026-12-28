"""Сборка комплекта. Следующим шагам передаются только проверенные digest."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

COMPONENTS = ("api", "web", "migrator")
REVISION = "org.opencontainers.image.revision"


def validate(data, repository):
    if not re.fullmatch("[0-9a-f]{40}", data["sha"]) or set(data["images"]) != set(COMPONENTS):
        raise ValueError("Неполный комплект")
    for name, ref in data["images"].items():
        if not ref or not re.fullmatch(re.escape(f"{repository}/{name}@sha256:") + "[0-9a-f]{64}", ref):
            raise ValueError(f"Недопустимая ссылка {name}")


def docker(*args):
    subprocess.run(["docker", *args], check=True)


def inspect(ref):
    return json.loads(subprocess.check_output(["docker", "image", "inspect", ref]))[0]


def verify(ref, sha):
    docker("pull", ref)
    image = inspect(ref)
    if ref not in image["RepoDigests"] or image["Config"]["Labels"].get(REVISION) != sha:
        raise ValueError("Образ не соответствует ревизии")
    return image["Id"]


def build(repo, sha):
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != sha:
        raise ValueError("Ревизия checkout изменилась")
    images = {}
    suffix = os.getenv("GITHUB_RUN_ID", "local") + "-" + os.getenv("GITHUB_RUN_ATTEMPT", "1")
    for name in COMPONENTS:
        path = f"{repo}/{name}"
        tag = f"{path}:sha-{sha}-{suffix}"
        docker("build", "--provenance=false", "--label", f"{REVISION}={sha}",
               "-f", f"infrastructure/release/{name}.Dockerfile", "-t", tag, ".")
        docker("push", tag)
        built = inspect(tag)
        ref, = (r for r in built["RepoDigests"] if r.startswith(path + "@"))
        if verify(ref, sha) != built["Id"]:
            raise ValueError(f"Образ {name} изменился")
        images[name] = ref
    manifest = dict(sha=sha, images=images)
    validate(manifest, repo)
    return manifest


if __name__ == "__main__":
    repository, commit, output = sys.argv[1:]
    Path(output).write_text(json.dumps(build(repository, commit), indent=2), encoding="utf-8")
