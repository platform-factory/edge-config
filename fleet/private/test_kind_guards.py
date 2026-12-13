"""Local target guards. No Docker process, host kubeconfig or credentials are used."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import kind_check as local


class KindGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "cluster.conf"
        self.name = "pf-edge-0123456789ab"
        self.context = "kind-" + self.name
        self.config = {
            "current-context": self.context,
            "clusters": [
                {
                    "name": self.context,
                    "cluster": {
                        "certificate-authority-data": "",
                        "server": "https://127.0.0.1:40001",
                    },
                }
            ],
            "contexts": [
                {"name": self.context, "context": {"cluster": self.context, "user": self.context}}
            ],
            "users": [
                {
                    "name": self.context,
                    "user": {"client-certificate-data": "", "client-key-data": ""},
                }
            ],
        }

    def verify(self, port="127.0.0.1:40001", extra=""):
        self.path.write_text(json.dumps(self.config))
        with patch.object(local, "run", side_effect=[port, "6443/tcp -> " + port + extra]):
            return local.verify_target(self.path, self.name)

    def test_expected_target(self):
        self.assertEqual(
            self.verify(), ["kubectl", "--kubeconfig", str(self.path), "--context", self.context]
        )

    def test_reject_foreign_endpoints_and_published_ports(self):
        for port in ("127.0.0.1:40002", "0.0.0.0:40001", "192.0.2.1:40001"):
            with self.subTest(port=port), self.assertRaises(ValueError):
                self.verify(port=port)
        with self.assertRaises(ValueError):
            self.verify(extra="\n8443/tcp -> 0.0.0.0:443")

    def test_reject_external_auth(self):
        self.config["users"][0]["user"]["exec"] = {}
        with self.assertRaises(ValueError):
            self.verify()

    def test_no_host_context(self):
        self.config["current-context"] = "another-cluster"
        with self.assertRaises(ValueError):
            self.verify()
        with patch.dict(os.environ, {"DOCKER_HOST": "tcp://remote.invalid:2375"}):
            with self.assertRaises(ValueError):
                local.isolate(self.path.parent, self.name)

    def test_clean_environment(self):
        with patch.dict(
            os.environ,
            {
                "DOCKER_HOST": "unix:///example.sock",
                "KUBECONFIG": "/outside",
                "CLOUDSDK_CONFIG": "/outside",
            },
        ):
            with patch.object(Path, "is_socket", return_value=True):
                local.isolate(self.path.parent, self.name)
            self.assertEqual(os.environ["KUBECONFIG"], str(self.path))
            self.assertEqual(os.environ["HOME"], str(self.path.parent))
            self.assertNotIn("CLOUDSDK_CONFIG", os.environ)
