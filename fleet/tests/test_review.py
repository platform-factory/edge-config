import json
from pathlib import Path
import subprocess
import sys
import unittest


FLEET = Path(__file__).resolve().parents[1]
REQUEST = json.loads((FLEET / "dev/hello-world.json").read_text())
CONFIRM = "--confirm-internal-preview"


def run_review(*args, text=None):
    return subprocess.run(
        [sys.executable, "-B", str(FLEET / "review.py"), *args],
        input=text, capture_output=True, text=True,
    )


class ReviewTests(unittest.TestCase):
    def assert_refused(self, result):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_default_is_closed(self):
        result = run_review()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["routes"], [])
        self.assertEqual(report["public"]["status"], "blocked")
        self.assertEqual(report["internal"]["status"], "disabled")

    def test_explicit_preview_matches_reviewed_sample(self):
        result = run_review(CONFIRM)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report, json.loads((FLEET / "tests/internal-review.json").read_text()))
        self.assertNotIn("kind", report)
        self.assertEqual(report["public"]["status"], "blocked")
        route, = report["routes"]
        self.assertEqual(route["kind"], "HTTPRoute")
        self.assertEqual(route["metadata"]["namespace"], "orders")
        self.assertEqual(route["spec"]["hostnames"], [REQUEST["internalHostname"]])
        self.assertEqual(route["spec"]["rules"], [{
            "matches": [{"method": "GET", "path": {"type": "Exact", "value": "/"}}],
            "backendRefs": [{"name": "hello-world", "port": 80}],
        }])

    def test_only_exact_hostnames(self):
        for field, other in [("internalHostname", "publicHostname"), ("publicHostname", "internalHostname")]:
            for host in [REQUEST[other], "*.dev.example.invalid", REQUEST[field] + ".other", "", None]:
                with self.subTest(field=field, host=host):
                    self.assert_refused(run_review(CONFIRM, "-", text=json.dumps({**REQUEST, field: host})))

    def test_missing_or_weakened_controls(self):
        for control in ["jwt", "tls", "waf"]:
            for remove in [True, False]:
                required = REQUEST["publicRequirements"].copy()
                if remove:
                    del required[control]
                else:
                    required[control] = "optional"
                with self.subTest(control=control, remove=remove):
                    proposal = {**REQUEST, "publicRequirements": required}
                    self.assert_refused(run_review(CONFIRM, "-", text=json.dumps(proposal)))

    def test_request_cannot_override_routing_or_grant_confirmation(self):
        for name in ["service", "port", "namespace", "parentRefs", "publicEnabled", "confirmInternal"]:
            with self.subTest(field=name):
                self.assert_refused(run_review("-", text=json.dumps({**REQUEST, name: True})))
        self.assert_refused(run_review("--confirm-internal"))
        self.assert_refused(run_review("--confirm-public-preview"))

    def test_malformed_or_duplicate_json(self):
        duplicate = '{"jwt":"optional",' + json.dumps(REQUEST["publicRequirements"])[1:]
        nested = json.dumps(REQUEST).replace(json.dumps(REQUEST["publicRequirements"]), duplicate)
        for text in ["{", "[]", json.dumps(REQUEST) * 2, nested]:
            self.assert_refused(run_review(CONFIRM, "-", text=text))
