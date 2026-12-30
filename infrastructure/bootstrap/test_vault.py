"""Одноразовый ключ владельца. Транспорт тестируется без доступа к сети."""
import io
import base64
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import run
from operations import Blocked
import recovery
import vault


class Vault(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.identity = self.base / "owner"
        subprocess.run(["age-keygen", "-o", self.identity], capture_output=True, check=True)
        self.recipient = subprocess.check_output(["age-keygen", "-y", self.identity]).decode().strip()
        self.config = dict(recipient=self.recipient, installation="a"*32, host="b"*64, mac="c"*64)
        self.receiver = self.base / "mon"
        self.receiver.mkdir()
        self.sender = self.base / "app"
        self.sender.mkdir()
        self.sent = []

    def transfer(self, operation, data):
        if data:
            self.sent.append(data)
        return vault.receive(self.receiver, operation, io.BytesIO(data))

    def sync(self, keys, transfer=None):
        return vault.sync(self.sender, self.config, "keys", keys, transfer or self.transfer)

    def test_change_revoke_repeat_and_lost_ack(self):
        keys = {"key-1.xml": "secret-1"}
        self.sync(keys)
        self.sync(keys)
        self.assertEqual(len(self.sent), 1)
        keys["key-2.xml"] = "secret-2"
        self.sync(keys)
        keys["revocation-1.xml"] = "revoked"
        self.sync(keys)
        self.assertEqual(len(self.sent), 3)
        content = (self.receiver / "keys.age").read_bytes()
        self.assertNotIn(b"secret", content)
        self.assertEqual(vault.open_packet(self.config, self.identity, "keys", content), keys)
        keys["key-3.xml"] = "secret-3"
        def disconnected(operation, data):
            answer = self.transfer(operation, data)
            if data:
                raise OSError("reply lost")
            return answer
        with self.assertRaises(OSError):
            self.sync(keys, disconnected)
        self.sync(keys)
        self.assertEqual(len(self.sent), 4)
        self.assertEqual((self.receiver / "keys.age").read_bytes(), self.sent[-1])

    def test_wrong_installation_host_kind_mac_or_corruption_is_rejected(self):
        self.sync({"key-1.xml": "hidden"})
        data = self.sent[0]
        for field in ("host", "installation", "mac"):
            with self.assertRaises(ValueError):
                vault.open_packet(dict(self.config, **{field: "e"*64}), self.identity, "keys", data)
        with self.assertRaises(ValueError):
            vault.open_packet(self.config, self.identity, "history", data)
        with self.assertRaises(ValueError):
            vault.open_packet(self.config, self.identity, "keys", data[:-3])
        for op in ("put ../bad " + "a"*64, "get keys", "put keys " + "a"*64):
            with self.assertRaises(ValueError):
                self.transfer(op, data)
        self.assertEqual((self.receiver / "keys.age").read_bytes(), data)

    def test_unavailable_receiver_preserves_the_ciphertext_for_retry(self):
        keys = {"key-1.xml": "hidden"}
        failed = []
        def offline(operation, data):
            if data:
                failed.append(data)
                raise OSError()
            return self.transfer(operation, data)
        with self.assertRaises(OSError):
            self.sync(keys, offline)
        self.sync(keys)
        self.assertEqual(failed, self.sent)
        for file in self.sender.iterdir():
            self.assertNotIn(b"hidden", file.read_bytes())
        self.assertFalse(list(self.receiver.glob("*.dump.age")))

    def test_only_matching_generations_can_be_opened_together(self):
        keys = {"key-1.xml": "secret-1"}
        digest = self.sync(keys)
        history = {"current.json": "{}"}
        vault.sync(self.sender, self.config, "history", dict(keys=digest, files=history), self.transfer)
        def load():
            return vault.open_bundle(self.config, self.identity, (self.receiver / "keys.age").read_bytes(),
                                     (self.receiver / "history.age").read_bytes())
        self.assertEqual(load(), dict(keys=keys, history=history))
        self.sync(dict(keys, other="second"))
        with self.assertRaises(ValueError):
            load()

    def test_owner_reads_matching_packets_and_preserves_probe(self):
        keys = {"key-1.xml": "secret-1"}
        digest = self.sync(keys)
        history = {"current.json": "{}", "events.jsonl": "first\nsecond\n"}
        vault.sync(self.sender, self.config, "history", dict(keys=digest, files=history), self.transfer)
        journal = dict(id=self.config["installation"], material=dict(files=dict(application=dict(
            mac=self.config["mac"], recipient=self.recipient + "\n"))))
        def fetch(previous):
            def read(mon, script, reason):
                name = "keys.age" if "keys.age" in script else "history.age"
                return base64.b64encode((self.receiver / name).read_bytes()).decode()
            with patch.object(recovery, "inspect", side_effect=read):
                return recovery.download(None, self.identity, journal, self.config["host"], previous)
        local = dict(probe={"cookie": "probe"}, last_attempt_at=17, history={"events.jsonl": "first\n"})
        data = fetch(local)
        self.assertEqual((data["keys"], data["history"]), (keys, history))
        self.assertEqual((data["probe"], data["last_attempt_at"]), (local["probe"], 17))
        with self.assertRaises(Blocked):
            fetch(dict(local, history={"events.jsonl": "another\n"}))
        (self.receiver / "keys.age").write_bytes(b"damaged")
        with self.assertRaises(Blocked):
            fetch(local)
