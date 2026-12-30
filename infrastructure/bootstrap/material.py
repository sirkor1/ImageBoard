"""Материал первого запуска. Закрытые ключи УЦ не передаются на узлы."""
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

from first_access import cmd
from inputs import require

PHASES = ("bootstrap", "identity", "users", "communities", "posts", "comments", "voting",
          "moderation", "reading_history")


def certificate(directory, name, address=None, ca=None):
    key, cert = directory / (name + ".key"), directory / (name + ".crt")
    args = ["openssl", "req", "-new", "-nodes", "-newkey", "rsa:2048", "-keyout", key,
            "-subj", "/CN=" + name]
    if ca:
        ext = directory / "ext"
        ext.write_text(f"subjectAltName=IP:{address}\nbasicConstraints=critical,CA:FALSE\n"
                       "extendedKeyUsage=serverAuth,clientAuth\n")
        csr = cmd(*args, reason="certificate_request")
        cmd("openssl", "x509", "-req", "-days", "365", "-CA", directory / (ca + ".crt"),
            "-CAkey", directory / (ca + ".key"), "-CAcreateserial", "-extfile", ext,
            "-out", cert, data=csr, reason="certificate_issue")
    else:
        cmd(*args, "-x509", "-days", "1825", "-out", cert, reason="certificate_authority")
    return key.read_text(), cert.read_text()


def generate(nodes, demo, settings):
    app, db, mon = nodes
    db_ip = db.config["ansible_host"]
    endpoint = f"{db_ip}:{demo['db_port']}/{demo['database']}?sslmode=verify-full"
    passwords = {"ib_" + phase: secrets.token_hex(32) for phase in PHASES}
    passwords["imageboard_api"] = secrets.token_hex(32)
    files = {
        "application": {
            "api.env": "PGPASSWORD=" + passwords["imageboard_api"] + "\n",
            "roles.env": "".join(f"IMAGEBOARD_DSN_{p.upper()}=postgres://ib_{p}:"
                                 f"{passwords['ib_' + p]}@{endpoint}\n" for p in PHASES)},
        "database": {
            "roles.env": "".join(f"{user}={value}\n" for user, value in passwords.items()),
            "recipient": settings["recipient"] + "\n",
            **{name: secrets.token_hex(32) + "\n" for name in ("postgres", "exporter", "backup")}},
        "monitoring": {
            "telegram": settings["telegram_token"], "grafana": secrets.token_hex(32),
            "known_hosts": f"[{db_ip}]:2222 {db.host['host_key']}\n"}}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        cmd("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", root / "pull")
        files["monitoring"]["pull"] = (root / "pull").read_text()
        files["database"]["authorized_keys"] = "restrict " + (root / "pull.pub").read_text()
        cmd("ssh-keygen", "-q", "-t", "ed25519", "-C", "ib_recovery", "-N", "", "-f", root / "send")
        files["monitoring"]["recovery_authorized"] = "restrict " + (root / "send.pub").read_text()
        files["application"].update(
            send=(root / "send").read_text(), recipient=settings["recipient"] + "\n",
            mac=secrets.token_hex(32) + "\n",
            recovery_known=f"[{mon.config['ansible_host']}]:2223 {mon.host['host_key']}\n")
        _, ca = certificate(root, "telemetry")
        for group, node in zip(files, (app, db, mon), strict=True):
            key, cert = certificate(root, group, node.config["ansible_host"], "telemetry")
            files[group].update({"ca.pem": ca, "key.pem": key, "cert.pem": cert})
        _, files["application"]["pg-ca.pem"] = certificate(root, "postgres")
        key, cert = certificate(root, "server", db_ip, "postgres")
        files["database"].update({"server.key": key, "server.crt": cert})
        issuers = {name: (root / (name + ".key")).read_text() for name in ("telemetry", "postgres")}
    return {"files": files, "issuers": issuers}


def unpack(material, directory):
    for group, files in material["files"].items():
        require(group in ("application", "database", "monitoring"), "secret_group")
        folder = directory / "demo" / group
        folder.mkdir(parents=True, mode=0o700)
        for name, value in files.items():
            require(name not in ("", ".", "..") and Path(name).name == name, "secret_file")
            path = folder / name
            path.touch(mode=0o600)
            path.write_text(value)
