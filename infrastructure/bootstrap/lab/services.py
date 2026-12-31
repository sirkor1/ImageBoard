"""Заменяем только внешние источники пакетов, DNS и выдачу сертификата."""
import io
import tarfile

from first_access import cmd
from lab.registry import issue


def prepare_images(node):
    with node.connection(True) as root:
        def execute(script, data=b""):
            cmd("ssh", "-T", "-F", root / "ssh", node.name, "sudo -k -S -p '' " + script,
                data=(node.keys["password"] + "\n").encode() + data, timeout=1200,
                reason=node.name + ":offline_images")

        execute("docker load -i /dev/vdb")
        if node.name == "APP-01":
            cert, key = issue("lab.invalid")
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w") as archive:
                archive.add(cert, "etc/letsencrypt/live/lab.invalid/fullchain.pem")
                archive.add(key, "etc/letsencrypt/live/lab.invalid/privkey.pem")
                archive.add(cert, "usr/local/share/ca-certificates/lab.crt")
                archive.add(issue("ghcr.io")[0], "etc/docker/certs.d/ghcr.io/ca.crt")
                archive.add(issue("ghcr.io")[0], "usr/local/share/ca-certificates/registry.crt")
            execute("tar -C / -xf -", data.getvalue())
            execute("""sh -ec 'mkdir -p /etc/letsencrypt/renewal
echo "renew_hook = systemctl reload nginx" >/etc/letsencrypt/renewal/lab.invalid.conf
echo "127.0.0.1 lab.invalid" >> /etc/hosts
echo "192.0.2.1 ghcr.io token.actions.githubusercontent.com" >> /etc/hosts
update-ca-certificates'""")
        print(node.name, "OK локальный кэш образов", flush=True)
