#!/usr/bin/env python3
"""Regression tests for the Python embedded in deploy-host.sh."""

import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).with_name("deploy-host.sh").read_text()
UPDATE = SCRIPT.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
HOST = '''services:
  voice:
    image: "old:tag"
    network_mode: host
    environment:
      VOICE_RELAY_ENABLED: "true"
      VOICE_RELAY_PUBLIC_IP: "192.0.2.1"
      VOICE_RELAY_UDP_PORT_MIN: "40000"
      VOICE_RELAY_UDP_PORT_MAX: "40099"
    secrets:
      - token

secrets:
  token:
    file: .secrets/token
volumes:
  data:
'''
BRIDGE = HOST.replace('    network_mode: host\n', '')


def update(path, dry_run="false", *zoe):
    return subprocess.run(
        [sys.executable, "-", str(path), "new:tag", "192.0.2.1", "40000", "40099", dry_run, *zoe],
        input=UPDATE, text=True, capture_output=True, check=True,
    )


ZOE = ("https://zoe.example", "/srv/zoe/runner-token", "7")


class DeployHostTest(unittest.TestCase):
    def test_host_and_bridge(self):
        for source, host in ((HOST, True), (BRIDGE, False)):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "compose.yaml"
                path.write_text(source)
                update(path, "true")
                self.assertEqual(path.read_text(), source)
                update(path)
                actual = path.read_text()
                expected = source.replace('image: "old:tag"', 'image: "new:tag"')
                if not host:
                    expected = expected.replace('\n\nsecrets:', '\n    ports:\n      - "40000-40099:40000-40099/udp"\n\nsecrets:')
                self.assertEqual(actual, expected)
                # PyYAML is optional; exact fixture comparison above also checks structure.
                try:
                    import yaml
                except ImportError:
                    pass
                else:
                    parsed = yaml.safe_load(actual)
                    self.assertEqual("ports" in parsed["services"]["voice"], not host)
                    self.assertIn("token", parsed["secrets"])
                    self.assertIn("data", parsed["volumes"])
                update(path)
                self.assertEqual(path.read_text(), actual)

    def test_existing_ports_and_sibling(self):
        source = BRIDGE.replace('    secrets:\n', '    ports:\n      - "127.0.0.1:8080:80"\n    secrets:\n', 1)
        source = source.replace('\nsecrets:\n', '\n  other:\n    image: other:tag\nsecrets:\n', 1)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "compose.yaml"
            path.write_text(source)
            update(path)
            actual = path.read_text()
            self.assertIn('      - "127.0.0.1:8080:80"\n      - "40000-40099:40000-40099/udp"\n    secrets:', actual)
            update(path)
            self.assertEqual(path.read_text(), actual)


class ZoeOptionsTest(unittest.TestCase):
    def test_adds_and_replaces_zoe_settings_idempotently(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "compose.yaml"
            path.write_text(HOST)
            update(path, "false", *ZOE)
            actual = path.read_text()
            for line in ('VOICE_UPSTREAM_ROUTE: "avas"', 'VOICE_ZOE_URL: "https://zoe.example"',
                         'VOICE_ZOE_TOKEN_FILE: "/run/secrets/zoe_runner_token"', 'VOICE_ZOE_GATEWAY_API_KEY_ID: "7"',
                         '- "/srv/zoe/runner-token:/run/secrets/zoe_runner_token:ro"'):
                self.assertEqual(actual.count(line), 1, line)
            update(path, "false", *ZOE)
            self.assertEqual(path.read_text(), actual)
            update(path, "false", "https://zoe.example", "/srv/zoe/other", "9")
            changed = path.read_text()
            self.assertIn('VOICE_ZOE_GATEWAY_API_KEY_ID: "9"', changed)
            self.assertEqual(changed.count("/run/secrets/zoe_runner_token"), 2)
            self.assertIn("/srv/zoe/other:", changed)
            self.assertNotIn("/srv/zoe/runner-token", changed)

    def test_without_options_keeps_existing_zoe_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "compose.yaml"
            path.write_text(HOST)
            update(path, "false", *ZOE)
            configured = path.read_text()
            update(path)
            self.assertEqual(path.read_text(), configured)


class ZoeValidationTest(unittest.TestCase):
    def run_script(self, *args):
        return subprocess.run(["bash", str(pathlib.Path(__file__).with_name("deploy-host.sh")), *args],
                              text=True, capture_output=True)

    def test_dry_run_install_renders_zoe_and_rejects_partial_or_invalid(self):
        base = ["install", "--run-id", "1", "--dry-run", "--public-ip", "192.0.2.1"]
        if __import__("os").geteuid() != 0:
            self.skipTest("deploy-host.sh requires root")
        ok = self.run_script(*base, "--zoe-url", ZOE[0], "--zoe-token-file", ZOE[1], "--zoe-key-id", ZOE[2])
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn('VOICE_ZOE_GATEWAY_API_KEY_ID: "7"', ok.stdout)
        self.assertIn(':/run/secrets/zoe_runner_token:ro', ok.stdout)
        self.assertNotEqual(self.run_script(*base, "--zoe-url", ZOE[0]).returncode, 0)
        self.assertNotEqual(self.run_script(*base, "--zoe-url", "http://zoe.example", "--zoe-token-file", ZOE[1], "--zoe-key-id", "7").returncode, 0)
        self.assertNotEqual(self.run_script(*base, "--zoe-url", ZOE[0], "--zoe-token-file", ZOE[1], "--zoe-key-id", "0").returncode, 0)


if __name__ == "__main__":
    unittest.main()
