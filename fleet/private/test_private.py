"""Local Helm hardening checks and an optional network-disabled Envoy integration test."""

import io
import json
import os
from pathlib import Path
import ssl
import subprocess
import tarfile
import tempfile
import unittest

import jwt
import yaml

import gateway as g


class PrivateEdge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = g.new_key()
        cls.jwks = g.public_keys(cls.key)
        cls.docs = g.render(cls.jwks)
        cls.config = yaml.safe_load(cls.docs["private-envoy/ConfigMap"]["data"]["envoy.yaml"])

    def test_smoke_client_tls(self):
        with tempfile.TemporaryDirectory() as tmp:
            cert = Path(tmp) / "tls.crt"
            cert.write_bytes(g.certificate(self.key))
            tls = g.client_tls(cert)
        self.assertGreaterEqual(tls.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertTrue(tls.check_hostname)
        self.assertEqual(tls.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(tls.cert_store_stats()["x509"], 1)

    def test_only_private_objects(self):
        self.assertEqual(
            {o["kind"] for o in self.docs.values()},
            {"Service", "Deployment", "ResourceQuota", "NetworkPolicy", "ConfigMap"},
        )
        quota = self.docs["no-public-services/ResourceQuota"]
        self.assertEqual(
            quota["spec"]["hard"], {"services.loadbalancers": "0", "services.nodeports": "0"}
        )
        deploy = self.docs["private-envoy/Deployment"]["spec"]["template"]
        spec = deploy["spec"]
        self.assertFalse(spec["automountServiceAccountToken"])
        self.assertFalse(spec.get("hostNetwork"))
        (container,) = spec["containers"]
        self.assertEqual(container["image"], g.IMAGE)
        self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])
        self.assertEqual(container["securityContext"]["capabilities"]["drop"], ["ALL"])
        self.assertEqual(
            [v["secret"]["secretName"] for v in spec["volumes"] if "secret" in v],
            ["private-envoy-tls"],
        )
        self.assertNotIn("PRIVATE KEY", json.dumps(self.docs))
        self.assertEqual(
            self.docs["private-envoy/Service"]["spec"]["selector"], deploy["metadata"]["labels"]
        )

    def test_network_boundary(self):
        policy = self.docs["hello-world-private-envoy/NetworkPolicy"]
        self.assertEqual(policy["metadata"]["namespace"], "orders")
        match = {"matchLabels": {"app.kubernetes.io/name": "hello-world"}}
        self.assertEqual(policy["spec"]["podSelector"], match)
        (allow,) = policy["spec"]["ingress"]
        self.assertEqual(
            allow["from"],
            [
                {
                    "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "edge"}},
                    "podSelector": {"matchLabels": {"app.kubernetes.io/name": "private-envoy"}},
                }
            ],
        )
        self.assertEqual(allow["ports"], [{"protocol": "TCP", "port": 8080}])
        control = self.docs["private-envoy-boundary/NetworkPolicy"]["spec"]
        self.assertEqual(control["podSelector"], {})
        self.assertEqual(control["policyTypes"], ["Ingress", "Egress"])
        self.assertEqual(control["egress"][0]["to"][0]["podSelector"], match)
        self.assertEqual(len(control["ingress"]), 1)

    def test_route(self):
        self.assertEqual(set(self.config), {"static_resources"})
        static = self.config["static_resources"]
        (cluster,) = static["clusters"]
        endpoint = cluster["load_assignment"]["endpoints"][0]["lb_endpoints"][0]["endpoint"]
        self.assertEqual(
            endpoint["address"]["socket_address"],
            {"address": "hello-world.orders.svc.cluster.local", "port_value": 80},
        )
        (listener,) = static["listeners"]
        (chain,) = listener["filter_chains"]
        self.assertEqual(chain["transport_socket"]["name"], "envoy.transport_sockets.tls")
        hcm = chain["filters"][0]["typed_config"]
        (host,) = hcm["route_config"]["virtual_hosts"]
        self.assertEqual(host["domains"], [g.HOST])
        (route,) = host["routes"]
        self.assertEqual(
            route["match"],
            {"path": "/", "headers": [{"name": ":method", "string_match": {"exact": "GET"}}]},
        )
        self.assertEqual(route["route"]["cluster"], cluster["name"])
        auth, router = hcm["http_filters"]
        self.assertEqual(router["name"], "envoy.filters.http.router")
        self.assertEqual(auth["name"], "envoy.filters.http.jwt_authn")
        jwt_config = auth["typed_config"]
        self.assertEqual(
            jwt_config["rules"],
            [{"match": {"prefix": "/"}, "requires": {"provider_name": "development"}}],
        )
        provider = jwt_config["providers"]["development"]
        self.assertTrue(provider["require_expiration"])
        self.assertFalse(provider["forward"])
        self.assertEqual(provider["audiences"], [g.AUDIENCE])
        self.assertEqual(provider["issuer"], g.ISSUER)
        self.assertEqual(json.loads(provider["local_jwks"]["inline_string"]), self.jwks)
        jwt.decode(
            g.token(self.key),
            self.key.public_key(),
            algorithms=["RS256"],
            issuer=g.ISSUER,
            audience=g.AUDIENCE,
        )

    def test_operator_state_cannot_cross_clusters(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "outside-git"
            instance, _ = g.identity(state, "orders-uid", True)
            self.assertEqual(instance, g.identity(state, "orders-uid", False)[0])
            with self.assertRaises(ValueError):
                g.identity(state, "different-uid", False)
            state.chmod(0o755)
            with self.assertRaises(ValueError):
                g.identity(state, "orders-uid", False)

    @unittest.skipUnless(os.environ.get("TEST_ENVOY") == "1", "requires Docker")
    def test_real_envoy(self):
        # Validate the exact chart config. For traffic tests, replace only upstream
        # discovery with an in-container static loopback responder.
        live_config = self.docs["private-envoy/ConfigMap"]["data"]["envoy.yaml"]
        test = yaml.safe_load(live_config)
        static = test["static_resources"]
        cluster = static["clusters"][0]
        cluster["type"] = "STATIC"
        del cluster["dns_lookup_family"]
        endpoint = cluster["load_assignment"]["endpoints"][0]["lb_endpoints"][0]["endpoint"]
        endpoint["address"]["socket_address"] = {"address": "127.0.0.1", "port_value": 18080}
        hcm = static["listeners"][0]["filter_chains"][0]["filters"][0]
        static["listeners"].append(
            {
                "name": "stub",
                "address": {"socket_address": {"address": "127.0.0.1", "port_value": 18080}},
                "filter_chains": [
                    {
                        "filters": [
                            {
                                "name": hcm["name"],
                                "typed_config": {
                                    "@type": hcm["typed_config"]["@type"],
                                    "stat_prefix": "stub",
                                    "route_config": {
                                        "name": "mock",
                                        "virtual_hosts": [
                                            {
                                                "name": "mock",
                                                "domains": ["*"],
                                                "routes": [
                                                    {
                                                        "match": {"prefix": "/"},
                                                        "direct_response": {
                                                            "status": 200,
                                                            "body": {
                                                                "inline_string": "Hello, World!"
                                                            },
                                                        },
                                                    }
                                                ],
                                            }
                                        ],
                                    },
                                    "http_filters": [hcm["typed_config"]["http_filters"][-1]],
                                },
                            }
                        ]
                    }
                ],
            }
        )
        key = g.new_key()
        files = {
            "tls.crt": g.certificate(key),
            "tls.key": g.private(key),
            "live.yaml": live_config.encode(),
            "test.json": json.dumps(test).encode(),
        }
        good = g.token(self.key)
        for name, method, path, bearer in (
            ("01", "GET", "/", None),
            ("02", "GET", "/", g.token(g.new_key())),
            ("03", "GET", "/", g.token(self.key, iss="wrong")),
            ("04", "GET", "/", g.token(self.key, aud="wrong")),
            ("05", "GET", "/", g.token(self.key, exp=1)),
            ("06", "POST", "/", good),
            ("07", "GET", "/healthz", good),
            ("08", "GET", "/", good),
        ):
            auth = "Authorization: Bearer " + bearer + "\r\n" if bearer else ""
            data = f"{method} {path} HTTP/1.1\r\nHost: {g.HOST}\r\n{auth}Connection: close\r\n\r\n"
            files["request" + name] = data.encode()
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as tar:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        script = """
        set -eu
        cd /tls
        tar xf -
        envoy --mode validate -c /tls/live.yaml --log-level error >/dev/null
        envoy -c /tls/test.json --concurrency 1 --log-level error &
        sleep 1
        for req in request*; do
          openssl s_client -quiet -connect 127.0.0.1:8443 -CAfile tls.crt \\
            -verify_return_error -verify_hostname "$1" -servername "$1" <"$req" >reply
          awk 'NR==1 {print $2}' reply
        done
        grep -q 'Hello, World!' reply
        """
        out = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network=none",
                "-i",
                "--tmpfs",
                "/tls",
                "--entrypoint",
                "/bin/sh",
                g.IMAGE,
                "-c",
                script,
                "test",
                g.HOST,
            ],
            input=stream.getvalue(),
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(out.returncode, 0, out.stderr.decode()[-480:])
        codes = out.stdout.decode().strip().splitlines()
        self.assertEqual(len(codes), 8)
        self.assertTrue(all(code in ("401", "403") for code in codes[:5]), codes)
        self.assertEqual(codes[-3:], ["404", "404", "200"])
