"""Выбор и резерв комплекта. Исполняется только код доверенной ревизии workflow."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZipFile

import bundle
import preview
from build_record import REPO, WORKFLOW, manifest, validate_build
from candidate import git, next_version, changes, PREFIX, VERSION
from identity import configuration_confirmed, configuration_digest
from publish import GitHub, publish
from revision import read_catalog
from schema import ONLINE, digest, read, save


def require(ok, reason="Несовпадение происхождения кандидата"):
    if not ok:
        raise ValueError(reason)


def number(value):
    require(re.fullmatch(r"[1-9][0-9]{0,19}", str(value)))
    return int(value)


def history(chain, sha, previous):
    require(sha in chain and (not previous or previous in chain and chain.index(sha) < chain.index(previous)),
            "Кандидат вне main или устарел. Для возврата используйте Rollback")


def compatibility(base, target, policies=None):
    require(all(target.get(k) == v for k, v in base.items()), "Изменена принятая миграция")
    for key in sorted(target.keys() - base.keys()):
        record = target[key]
        reason = (policies or {}).get(key, "unknown")
        require(record["risk"] == "expand" and record.get("online") == ONLINE,
                f"SQL {key} ({reason}) требует отдельного обслуживания. API остаётся в работе")


def archive(raw, name, sha256):
    require(len(raw) < 2**21 and sha256 == "sha256:" + hashlib.sha256(raw).hexdigest())
    with ZipFile(io.BytesIO(raw)) as z:
        require(z.namelist() == [name] and z.getinfo(name).file_size < 2**20)
        return json.loads(z.read(name))


def unpack(meta, raw, run):
    require(meta["expired"] is False and meta["id"] > 0 and
            meta["name"] == f"build-{run['head_sha']}-{run['run_attempt']}" and
            meta["workflow_run"]["id"] == run["id"] and meta["workflow_run"]["head_sha"] == run["head_sha"])
    record = archive(raw, "build.json", meta["digest"])
    validate_build(record, run)
    # SHA приложения может быть старше HEAD только при одинаковом комплекте управления.
    # Повторно проверяется при резерве и выдаче манифеста в approved().
    require(record["infrastructure"]["files"] == manifest.build(),
            "Сборка несовместима с ревизией управления. Выберите сборку с теми же входами поставки")
    return record


def download(artifact):
    # gh следует подписанному перенаправлению GitHub. Не распаковываем пути из архива.
    return subprocess.check_output(["gh", "api", f"repos/{REPO}/actions/artifacts/{number(artifact)}/zip"],
                                   timeout=60)


def build_identity(record, artifact):
    return dict(id=record["run"], attempt=record["attempt"], artifact=artifact["id"],
                migratorPlan=record["migratorPlan"], digest=artifact["digest"],
                infrastructure=record["infrastructure"]["sha256"])


def select(api, run_id, attempt, *, fetch=None):
    if not run_id:
        require(not attempt, "Для номера попытки укажите запуск")
        results = api.request("actions/workflows/build-candidate.yml/runs?event=push&branch=main&status=success&per_page=1")
        require(results["workflow_runs"], "Нет проверенных сборок")
        run_id = results["workflow_runs"][0]["id"]
    path = f"actions/runs/{number(run_id)}"
    run = api.request(path + (f"/attempts/{number(attempt)}" if attempt else ""))
    require(run["id"] == number(run_id) and (not attempt or run["run_attempt"] == number(attempt)))
    require(run["path"] == WORKFLOW and run["conclusion"] == "success")
    name = f"build-{run['head_sha']}-{run['run_attempt']}"
    response = api.request(path + "/artifacts?per_page=100")
    items = {a["name"]: a for a in response["artifacts"]}
    require(len(items) == response["total_count"] and name in items, "Не найден однозначный комплект")
    suffix = "-" + str(run["run_attempt"])
    names = [name, "stand-" + run["head_sha"] + suffix]

    def check_artifacts(required):
        require(all(k in items and items[k]["expired"] is False and items[k]["size_in_bytes"] > 0
                    and items[k]["workflow_run"]["id"] == run["id"]
                    and items[k]["workflow_run"]["head_sha"] == run["head_sha"]
                    and re.fullmatch("sha256:[0-9a-f]{64}", items[k]["digest"]) for k in required),
                "Истёк срок хранения или нет обязательного отчёта")

    check_artifacts(names)
    meta = items[name]
    record = unpack(meta, (fetch or download)(number(meta["id"])), run)
    if record["format"] == 1:
        extra = [s + "-results" + suffix for s in ("dotnet", "java-http", "web")]
        check_artifacts(extra)
        names.extend(extra)
    return record, meta, min(items[k]["expires_at"] for k in names)


def latest(api, *, initial=False):
    if initial:
        page = 1
        while True:
            batch = api.request(f"releases?per_page=100&page={page}")
            if any(not item["draft"] and not item["prerelease"] for item in batch):
                break
            if len(batch) < 100:
                return None
            page += 1
    current = api.request("releases/latest")
    version = current["tag_name"]
    require(not current["draft"] and not current["prerelease"] and re.fullmatch(VERSION, version, re.ASCII))
    return version


def reserve(api, data, expected, *, resume_only=False):
    require(latest(api) == data["previousRelease"], "База выпуска изменилась")
    version, sha = data["version"], data["sha"]
    require(re.fullmatch(VERSION, version, re.ASCII) and re.fullmatch("[a-f0-9]{64}", expected))
    name, owner = "heads/" + PREFIX + version, "heads/release-reservations/" + version
    receipt = api.ref(owner)
    if not resume_only:
        require(api.ref("tags/" + version) is None, "Номер занят")
        current = api.ref(name)
        require(current is None or (receipt and current == sha), "Резерв другого плана")
    message = json.dumps(dict(run=data["run"], plan=expected, version=version), sort_keys=True)
    tree = api.request("git/commits/" + sha)["tree"]["sha"]
    if not receipt:
        require(not resume_only, "Нет квитанции резерва")
        # Создание ссылки атомарно. Потеря ответа после POST не требует удаления или перезаписи.
        commit = api.request("git/commits", "POST", dict(message=message, parents=[sha], tree=tree))
        api.request("git/refs", "POST", dict(ref="refs/" + owner, sha=commit["sha"]))
        receipt = api.ref(owner)
    require(receipt, "Резерв не подтверждён")
    record = api.request("git/commits/" + receipt)
    require(record["message"] == message and record["tree"]["sha"] == tree
            and [parent["sha"] for parent in record["parents"]] == [sha], "Резерв другого плана")
    if not resume_only and current is None:
        api.request("git/refs", "POST", dict(ref="refs/" + name, sha=sha))
    require(api.ref(name) == sha and api.ref(owner) == receipt and api.ref("tags/" + version) is None,
            "Резерв изменился")


def plan(api, env):
    sha = env["GITHUB_SHA"]
    require(sha == git("rev-parse", "HEAD"))
    record, artifact, expiry = select(api, env["BUILD_RUN"], env["BUILD_ATTEMPT"])
    app = record["sha"]
    previous = latest(api)
    base = git("rev-parse", "--verify", "refs/tags/" + previous + "^{commit}")
    history(git("rev-list", "--first-parent", sha).splitlines(), app, base)
    policies = {}
    schema = read_catalog(".", app, policies=policies)
    require(record["schema"] == schema, "Неверный каталог SQL")
    old = read_catalog(".", base)
    compatibility(old, schema, policies)
    reserved = git("for-each-ref", "--format=%(refname:strip=4)", "refs/remotes/origin/" + PREFIX,
                   "refs/remotes/origin/release-reservations/")
    version = next_version(previous, env["LEVEL"], reserved.splitlines() + git("tag", "--list").splitlines())
    cold = base == preview.FIRST_SHA and preview.first_update(previous, preview.FIRST_RUN, version)
    if cold:
        require(old == schema, "При первой замене нельзя менять схему БД")
    subjects = git("log", "--first-parent", "--format=- %s", f"{base}..{app}")
    run = f"https://github.com/{REPO}/actions/runs/{number(env['GITHUB_RUN_ID'])}"
    notes = env["NOTE"].strip() + "\n\n" + changes(subjects, REPO) + "\n\n[Проверки](" + record["url"] + ")"
    delivery = bundle.revision(bundle.payload(Path(__file__).resolve().parents[2]))
    data = dict(version=version, previousRelease=previous, sha=app, images=record["images"], run=run, delivery=delivery,
                schema=schema, reports=record["url"], control=sha,
                build=build_identity(record, artifact))
    value = dict(manifest=data, notes=notes.strip() + "\n")
    require(len(json.dumps(value).encode()) < 40000, "Слишком длинные заметки")
    save(Path("plan.json"), value)
    with open(env["GITHUB_OUTPUT"], "a") as out:
        print("checksum=" + digest(value), file=out)
        print("version=" + version, file=out)
    with open(env["GITHUB_STEP_SUMMARY"], "a") as out:
        print(f"### {previous} → {version}\n\nПриложение {app} · управление {sha}\n", file=out)
        if cold:
            print("**Короткий простой.** Замена API и Web на месте без миграций. При ошибке вернётся v0.1.1.\n", file=out)
        print(f"Проверена ревизия инфраструктуры {record['infrastructure']['sha256']} для обоих SHA", file=out)
        print(f"Комплект APP {delivery} · сборка {artifact['id']} · {artifact['digest']}\n", file=out)
        print(f"[Проверки]({record['url']}) · хранение до {expiry} · новых SQL {len(schema)-len(old)}", file=out)
        for key in sorted(set(schema) - set(old)):
            print(f"- {key} · {policies[key]} · обе версии читают и пишут · ожидание блокировки до 1 с "
                  "· при обрыве сверка без автоматического Down", file=out)
        print("\n" + notes.replace("<", "&lt;").replace(">", "&gt;") + "\n", file=out)
        for ref in record["images"].values():
            print("- " + ref, file=out)
        print("\nПлан " + digest(value), file=out)


def approved(api, env):
    meta = api.request("actions/artifacts/" + str(number(env["PLAN_ID"])))
    require(not meta["expired"] and meta["workflow_run"]["id"] == number(env["GITHUB_RUN_ID"]))
    value = archive(download(meta["id"]), "plan.json", meta["digest"])
    data = value["manifest"]
    require(digest(value) == env["EXPECTED"] and data["control"] == env["GITHUB_SHA"]
            and data["delivery"] == bundle.revision(bundle.payload(Path(__file__).resolve().parents[2])))
    build = data["build"]
    record, original, _ = select(api, build["id"], build["attempt"])
    require(build.get("migratorPlan") == record["migratorPlan"] == 1)
    require(build_identity(record, original) == build
            and all(record[k] == data[k] for k in ("sha", "schema", "images")))
    base = git("rev-parse", "--verify", "refs/tags/" + data["previousRelease"] + "^{commit}")
    candidate = read_catalog(".", data["sha"])
    require(candidate == data["schema"], "Каталог SQL не совпадает с утверждённым")
    compatibility(read_catalog(".", base), candidate)
    return value


def publish_verified(api, report, expected):
    data = report["manifest"]
    proof = report["proof"]
    validate_proof(report, expected)
    require(latest(api) in (data["previousRelease"], data["version"]), "База выпуска изменилась")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        save(folder / "manifest.json", data)
        save(folder / "verification.json", proof)
        (folder / "notes.md").write_text(report["notes"], encoding="utf-8")
        publish(api, folder)


def validate_proof(report, expected):
    data = report["manifest"]
    proof = report["proof"]
    require(re.fullmatch(VERSION, data["version"], re.ASCII) and proof == dict(
        environment="staging", result="verified", actualVersion=data["version"], sha=data["sha"],
        run=data["run"], schema=digest(data["schema"]), images=data["images"], plan=expected))
    require(digest(dict(manifest=data, notes=report["notes"])) == expected)


def confirmed(api, run, checksum):
    match = re.fullmatch(r"https://github\.com/sirkor1/ImageBoard/actions/runs/([1-9][0-9]{0,19})", run)
    require(match and re.fullmatch("[a-f0-9]{64}", checksum))
    require(configuration_confirmed(api.request, number(match[1]), checksum),
            "Нет подтверждения настроек исходного выпуска. Проверьте Create Release")


def main(mode, env):
    require(env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_EVENT_NAME"] == "workflow_dispatch"
            and env["GITHUB_REF"] == "refs/heads/main" and env["GITHUB_REF_PROTECTED"] == "true")
    if mode == "plan" and env.get("CONFIG_ONLY") == "true":
        require(env["TARGET"] == "staging" and not any(env[k] for k in ("BUILD_RUN", "BUILD_ATTEMPT", "NOTE")),
                "Для настройки staging оставьте номер сборки, попытку и заметку пустыми")
        with open(env["GITHUB_STEP_SUMMARY"], "a") as out:
            print("Только конфигурация", env["GITHUB_SHA"], file=out)
        with open(env["GITHUB_OUTPUT"], "a") as out:
            print("checksum=" + configuration_digest(env["GITHUB_SHA"]), file=out)
        return
    if mode == "verify":
        report = read(Path("proof.json"))
        expected = env["EXPECTED"] or report["proof"]["plan"]
        require(report["manifest"]["version"] == env["VERSION"])
        validate_proof(report, expected)
        if not env["EXPECTED"]:
            confirmed(GitHub(), report["manifest"]["run"], expected)
        with open(env["GITHUB_OUTPUT"], "a") as out:
            print("digest=" + digest(report), file=out)
            print("checksum=" + expected, file=out)
        return
    api = GitHub()
    if mode == "plan":
        plan(api, env)
    elif mode == "reserve":
        reserve(api, approved(api, env)["manifest"], env["EXPECTED"])
    elif mode in ("prepare", "preapply"):
        value = approved(api, env)
        reserve(api, value["manifest"], env["EXPECTED"], resume_only=True)
        if mode == "prepare":
            save(Path("plan.json"), value)
    elif mode == "publish":
        meta = api.request("actions/artifacts/" + str(number(env["PROOF_ID"])))
        require(not meta["expired"] and meta["workflow_run"]["id"] == number(env["GITHUB_RUN_ID"]))
        report = archive(download(meta["id"]), "proof.json", meta["digest"])
        require(digest(report) == env["PROOF_DIGEST"])
        publish_verified(api, report, env["EXPECTED"])
    else:
        raise ValueError("Недопустимый этап")


if __name__ == "__main__":
    main(sys.argv[1], os.environ)
