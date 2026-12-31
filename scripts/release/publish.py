"""Повтор публикации по локальному подтверждению, с повторной проверкой контейнеров."""
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.request import Request, urlopen

from candidate import PREFIX, VERSION, require_main
from schema import current, read, save


class GitHub:
    def __init__(self, repo=None, token=None):
        self.repo = repo or os.environ["GITHUB_REPOSITORY"]
        self.token = token or os.environ["GH_TOKEN"]

    def request(self, path, method="GET", body=None, upload=False):
        host = "uploads.github.com" if upload else "api.github.com"
        url = f"https://{host}/repos/{self.repo}/{path}"
        headers = {"Authorization": "Bearer " + self.token,
                   "Accept": "application/vnd.github+json", "Content-Type": "application/json"}
        if body is not None and not upload:
            body = json.dumps(body).encode()
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=30) as reply:
            return json.load(reply)

    def ref(self, name):
        for ref in self.request("git/matching-refs/" + name):
            if ref["ref"] == "refs/" + name:
                return ref["object"]["sha"]
        return None

    def tag_version(self, version, sha):
        self.request("git/refs", "POST", {"ref": "refs/tags/" + version, "sha": sha})

    def release(self, version):
        page = 1
        while True:
            batch = self.request(f"releases?per_page=100&page={page}")
            for release in batch:
                if release["tag_name"] == version:
                    return release
            if len(batch) < 100:
                return None
            page += 1

    def create(self, data, notes):
        return self.request("releases", "POST", dict(tag_name=data["version"], name=data["version"],
                            target_commitish=data["sha"], body=notes, draft=True))

    def upload(self, release, path):
        return self.request(f"releases/{release['id']}/assets?name={path.name}", "POST",
                            path.read_bytes(), upload=True)

    def finish(self, release):
        self.request(f"releases/{release['id']}", "PATCH", {"draft": False})


def publish(api, folder):
    data = read(folder / "manifest.json")
    version, sha = data["version"], data["sha"]
    proof = read(folder / "verification.json")
    if proof["result"] != "verified" or not re.fullmatch(VERSION, version):
        raise ValueError("Нет успешной проверки")
    if api.ref("heads/" + PREFIX + version) != sha:
        raise ValueError("Резерв версии не совпадает с SHA")
    tag = api.ref("tags/" + version)
    if tag is None:
        api.tag_version(version, sha)
    elif tag != sha:
        raise ValueError("Конфликт тега")
    notes = (folder / "notes.md").read_text(encoding="utf-8").strip()
    notes += f"\n\nПроверки API и Web пройдены. [Прогон]({data['run']})."
    release = api.release(version) or api.create(data, notes)
    paths = {name: folder / name for name in ("manifest.json", "verification.json")}
    expected = {name: "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest() for name, path in paths.items()}

    def check(current, *, complete):
        if (not current or current["id"] != release["id"] or current["tag_name"] != version
                or current["prerelease"] or (current.get("body") or "").replace("\r\n", "\n").strip() != notes):
            raise ValueError("Конфликт выпуска")
        actual = {asset["name"]: asset.get("digest") for asset in current["assets"]}
        if (len(actual) != len(current["assets"]) or not actual.items() <= expected.items()
                or (complete and actual != expected)):
            raise ValueError("Конфликт вложений")
        if api.ref("tags/" + version) != sha or api.ref("heads/" + PREFIX + version) != sha:
            raise ValueError("Тег или резерв изменился")
        return actual

    present = check(release, complete=not release["draft"])
    if release["draft"]:
        for name, path in paths.items():
            if name not in present:
                api.upload(release, path)
        draft = api.release(version)
        check(draft, complete=True)
        if draft["draft"]:
            api.finish(draft)
        published = api.release(version)
        check(published, complete=True)
        if published["draft"]:
            raise ValueError("Публикация не подтверждена")
    return data


def verified(root, version):
    if not re.fullmatch(VERSION, version):
        raise ValueError("Недопустимая версия")
    state = root / "state"
    marker = state / "pending-release.json"
    if marker.exists() and read(marker)["version"] != version:
        raise ValueError("Другой незавершённый выпуск")
    folder = state / "verified" / version
    if (state / "uncertain.json").exists() or (state / "schema-request.json").exists():
        raise ValueError("Нужна сверка схемы")
    data = read(folder / "manifest.json")
    if data["version"] != version or read(state / "current.json") != data:
        raise ValueError("Работающая версия изменилась")
    from deploy import confirm
    proof = read(folder / "verification.json")
    ids = {k: proof["actual"][k]["id"] for k in ("api", "web")}
    confirm(root, data, ids)
    # После Migrate Up новая схема может остаться под прежними контейнерами.
    if current(root, data["images"]["migrator"]) != data["schema"]:
        raise ValueError("После проверки изменилась схема БД")
    return folder, data


def published(root, data):
    state = root / "state"
    version = data["version"]
    (state / "published").mkdir(exist_ok=True)
    save(state / "published" / (version + ".json"), data)
    (state / "pending-release.json").unlink(missing_ok=True)
    print("GitHub Release", version, data["sha"])


def complete(root, version, api=None):
    folder, _ = verified(root, version)
    published(root, publish(api or GitHub(), folder))


if __name__ == "__main__":
    from deploy import locked
    require_main(os.environ["GITHUB_REF"])
    target = os.environ["TARGET"]
    if target not in ("staging", "production"):
        raise ValueError("Неизвестное окружение")
    root = Path("/srv/imageboard") / target
    with locked(root):
        complete(root, os.environ["VERSION"])
