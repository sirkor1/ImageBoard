import base64
import unittest

from access import render


def keys(i):
    key = bytes([i]) * 32
    return dict(wireguard=base64.b64encode(key).decode(),
                ssh="ssh-ed25519 " + base64.b64encode(
                    b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + key[::-1]).decode())


class Access(unittest.TestCase):
    def test_peers_cannot_share_keys_or_add_options(self):
        for invalid in ({"staging": keys(1), "production": keys(1)},
                        {"other": keys(1)}, {}, {"staging": dict(keys(2), wireguard="bad")},
                        {"staging": dict(keys(2), ssh=keys(2)["ssh"] + "\nextra")},
                        {"infra-apply": dict(keys(2), wireguard=keys(1)["wireguard"]),
                         "infra-plan": keys(1)}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                render(invalid)

    def test_server_fixes_scopes_and_no_private_key_is_rendered(self):
        for scope in ("production", "infra-plan", "infra-apply"):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                render({scope: keys(3)})
        files = render({"staging": keys(2)})
        self.assertEqual(set(files), {"peers.conf", "sshd.conf", "staging"})
        self.assertIn("AllowedIPs = 10.20.0.3/32", files["peers.conf"])
        self.assertNotIn("PrivateKey", files["peers.conf"])
        self.assertIn("ForceCommand /opt/imageboard/current/infrastructure/access/entry.sh staging",
                      files["sshd.conf"])
        self.assertNotIn("ib_control", files["sshd.conf"])
        self.assertIn("restrict ", files["staging"])
