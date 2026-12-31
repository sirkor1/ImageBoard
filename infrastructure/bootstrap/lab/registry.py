"""Только чтение локального OCI-архива через HTTPS. Запускается в --network none."""
from contextlib import ExitStack
import hashlib
import re
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import ssl
import tarfile
import threading

from lab.boot import LAB, command


def issue(name):
    key, cert = LAB / (name + ".key"), LAB / (name + ".crt")
    if not cert.exists():
        command("openssl", "req", "-nodes", "-newkey", "rsa:2048", "-x509", "-days", "2",
                "-keyout", key, "-out", cert, "-subj", "/CN=" + name, "-addext", "subjectAltName=DNS:" + name + (",DNS:token.actions.githubusercontent.com" if name == "ghcr.io" else ""))
    return cert, key


INITIAL_REGISTRY = {}
ACCESS = {}


def registry():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from lab.signing import encode
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    (LAB / "issuer").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))
    jwks = LAB / "jwks"
    jwks.write_text(json.dumps({"keys": [{"kty": "RSA", "use": "sig", "kid": "lab", "alg": "RS256",
                                         "e": "AQAB", "n": encode(key.public_key().public_numbers().n.to_bytes(256))}]}))
    INITIAL_REGISTRY["/.well-known/jwks"] = jwks, "application/json"
    refs, _ = serve(INITIAL_REGISTRY, "192.0.2.1")
    return refs


def layer(content, path, sql):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        name, raw = sql
        item = tarfile.TarInfo("sql/" + name)
        item.size = len(raw)
        archive.addfile(item, io.BytesIO(raw))
    raw = buffer.getvalue()
    value = "sha256:" + hashlib.sha256(raw).hexdigest()
    file = LAB / value
    file.write_bytes(raw)
    mime = "application/vnd.oci.image.layer.v1.tar"
    content[path + "/blobs/" + value] = file, mime
    return dict(digest=value, size=len(raw), mediaType=mime)


def blob(root, digest):
    if not re.fullmatch("sha256:[0-9a-f]{64}", digest):
        raise ValueError("OCI digest")
    source = root / digest[7:]
    if source.is_symlink() or not source.is_file():
        raise ValueError("OCI file")
    return source


def candidate_records(root, images):
    if set(images) != {"api", "web", "migrator"}:
        raise ValueError("OCI set")
    for name, ref in images.items():
        prefix = "ghcr.io/sirkor1/imageboard/" + name + "@"
        digest = ref.removeprefix(prefix)
        raw = blob(root, digest).read_bytes()
        if "sha256:" + hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("OCI manifest")
        yield dict(annotations={"io.containerd.image.name": name}, digest=digest,
                   size=len(raw), mediaType=json.loads(raw)["mediaType"])


def serve(content, address, revisions=(), *, sql=None):
    refs = {}
    fixture = Path("/images/schema.tar")
    with ExitStack() as stack:
        selected = LAB / "candidate.json"
        if selected.exists() and not sql:
            root = Path("/candidate")
            records = candidate_records(root, json.loads(selected.read_text())["images"])

            def stream(digest):
                return blob(root, digest).open("rb")
        else:
            source = stack.enter_context(tarfile.open(fixture if sql and fixture.is_file() else "/images/release.tar"))
            records = json.load(source.extractfile("index.json"))["manifests"]

            def stream(digest):
                return source.extractfile("blobs/" + digest.replace(":", "/"))

        for record in records:
            image = record["annotations"]["io.containerd.image.name"].split("/")[-1]
            name = image.split(":")[0].removeprefix("ib-")
            assert name in ("api", "web", "migrator")
            path = "/v2/sirkor1/imageboard/" + name
            digest = record["digest"]
            refs[name] = "ghcr.io" + path[3:] + "@" + digest
            with stream(digest) as src:
                manifest = json.load(src)
            for item in [record, manifest["config"], *manifest["layers"]]:
                value = item["digest"]
                file = LAB / value
                if not file.exists():
                    with stream(value) as src, file.open("wb") as out:
                        shutil.copyfileobj(src, out)
                assert file.stat().st_size == item["size"]
                with file.open("rb") as src:
                    assert value == "sha256:" + hashlib.file_digest(src, "sha256").hexdigest()
                if selected.exists() and item is manifest["config"]:
                    labels = json.loads(file.read_bytes())["config"]["Labels"]
                    assert labels["org.opencontainers.image.revision"] == json.loads(selected.read_text())["sha"]
                route = "/manifests/" if item is record else "/blobs/"
                content[path + route + value] = file, item["mediaType"]
            for sha in revisions:
                # У двух сборок одинаковые слои, разные метки исходной ревизии и digest.
                cfg = json.loads((LAB / manifest["config"]["digest"]).read_bytes())
                cfg["config"]["Labels"]["org.opencontainers.image.revision"] = sha
                layers = manifest["layers"].copy()
                if sql and name == "migrator":
                    layers.append(layer(content, path, sql[sha] if isinstance(sql, dict) else sql))
                    cfg["rootfs"]["diff_ids"].append(layers[-1]["digest"])
                    cfg.setdefault("history", []).append({"created_by": "lab"})
                updated = dict(manifest, layers=layers, config=store(content, path + "/blobs/", manifest["config"], cfg))
                item = store(content, path + "/manifests/", record, updated)
                refs.setdefault(sha, {})[name] = "ghcr.io" + path[3:] + "@" + item["digest"]

    if revisions and not sql:
        # После потери APP чистая ВМ забирает опубликованные digest из исходного зеркала.
        INITIAL_REGISTRY.update(content)
        if Path("/exchange/ready").is_file():
            # Второй процесс готовит выпуски, сервер первичной установки обслуживает замену APP.
            index = LAB / "published-images.json"
            current = json.loads(index.read_text()) if index.exists() else {}
            current.update({key: [path.name, mime] for key, (path, mime) in content.items()})
            tmp = index.with_suffix(".tmp")
            tmp.write_text(json.dumps(current))
            tmp.replace(index)

    class Registry(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_HEAD(self):
            if ACCESS and self.path.startswith("/v2/"):
                if self.headers.get("Authorization") != ACCESS["credential"]:
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", 'Basic realm="local"')
                    self.end_headers()
                    return
                ACCESS["verified"] = True
            if self.path == "/v2/":
                self.send_response(200)
                self.end_headers()
                return
            extra = LAB / "published-images.json"
            if self.path not in content and content is INITIAL_REGISTRY and extra.exists():
                for key, (name, mime) in json.loads(extra.read_text()).items():
                    assert re.fullmatch("sha256:[0-9a-f]{64}", name)
                    content[key] = LAB / name, mime
            if self.path not in content:
                self.send_error(404)
                return
            file, mime = content[self.path]
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(file.stat().st_size))
            self.send_header("Docker-Content-Digest", file.name)
            self.end_headers()
            if self.command == "GET":
                with file.open("rb") as stream:
                    shutil.copyfileobj(stream, self.wfile)

        do_GET = do_HEAD

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(*issue("ghcr.io"))
    server = ThreadingHTTPServer((address, 443), Registry)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return refs, server


def store(content, route, descriptor, data):
    raw = json.dumps(data).encode()
    value = "sha256:" + hashlib.sha256(raw).hexdigest()
    file = LAB / value
    file.write_bytes(raw)
    content[route + value] = file, descriptor["mediaType"]
    return dict(descriptor, digest=value, size=len(raw))
