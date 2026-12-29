"""Настоящее рукопожатие OpenSSH только на loopback одноразового контейнера."""
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest

from operations import Blocked
from preflight import READ_HOST, probe


class SSH(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not Path("/.dockerenv").exists() or {n for _, n in socket.if_nameindex()} != {"lo"}:
            raise RuntimeError("Нужен одноразовый контейнер с --network none")
        # StrictModes проверяет также все родительские каталоги authorized_keys.
        tmp = tempfile.TemporaryDirectory(dir="/root")
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        Path("/run/sshd").mkdir(exist_ok=True)
        for key in ("host", "client", "wrong"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", root / key],
                           check=True)
        cls.key = (root / "client").read_bytes()
        cls.wrong = (root / "wrong").read_bytes()
        cls.wrong_public = " ".join((root / "wrong.pub").read_text().split()[:2])
        cls.host = {"user": "root", "private_mac": "02:00:00:00:00:01", "address": "127.0.0.1",
                    "host_key": " ".join((root / "host.pub").read_text().split()[:2])}
        cls.config = {"private_interface": "ens6", "ansible_host": "10.10.0.10"}
        cls.response = root / "response"
        config = root / "sshd_config"
        config.write_text(f"""ListenAddress 127.0.0.1
HostKey {root}/host
PidFile {root}/pid
PermitRootLogin forced-commands-only
PasswordAuthentication no
DisableForwarding yes
AuthorizedKeysFile {root}/authorized_keys
""")
        (root / "authorized_keys").write_text(
            f'command="/bin/sh {cls.response}",restrict ' + (root / "client.pub").read_text())
        subprocess.run(["/usr/sbin/sshd", "-f", config], check=True)

    def test_only_pinned_machine_and_authorized_key_receive_probe(self):
        self.response.write_text('cat >/dev/null\nprintf "ready missing 20000000000 missing\\n"\n')
        actual = probe("APP-01", self.host, self.config, self.key)
        self.assertEqual({"address": True, "docker": False, "free": 20_000_000_000,
                          "telemetry": "missing"}, actual)
        with self.assertRaisesRegex(Blocked, "host_key"):
            probe("APP-01", {**self.host, "host_key": self.wrong_public}, self.config, self.key)
        with self.assertRaisesRegex(Blocked, "ssh_identity"):
            probe("APP-01", self.host, self.config, self.wrong)

    def test_no_remote_text_in_error(self):
        self.response.write_text('cat >/dev/null\necho DO-NOT-LOG >&2\nexit 1\n')
        with self.assertRaises(Blocked) as error:
            probe("APP-01", self.host, self.config, self.key)
        self.assertEqual("APP-01:privilege", str(error.exception))

    def test_db_reports_forwarder_status_instead_of_reading_agent_file(self):
        subprocess.run(["sh", "-n"], input=READ_HOST.encode(), check=True)
        config = {**self.config, "project": "ib-demo"}
        self.response.write_text(
            'cat >/dev/null\ncase "$SSH_ORIGINAL_COMMAND" in\n'
            '  *" disabled ib-demo") echo ready ready 20000000000 stopped ;;\n'
            '  *) exit 44 ;;\nesac\n')
        self.assertEqual("stopped", probe("DB-01", self.host, config, self.key)["telemetry"])
        self.response.write_text('cat >/dev/null\necho ready ready 20000000000 missing\n')
        with self.assertRaisesRegex(Blocked, "unexpected_probe"):
            probe("DB-01", self.host, config, self.key)
