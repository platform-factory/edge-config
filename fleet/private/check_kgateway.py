"""Review the official kgateway charts and schema compatibility without installing them."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import jsonschema
import yaml

from gateway import HELM, HERE, HOST, new_key, public_keys, require

sys.path.insert(0, str(HERE.parent))
import review  # noqa: E402

VERSION = "v2.5.2"
DIGESTS = {
    "kgateway-crds-v2.5.2.tgz": "f013c8bd103d74e7dfa7cf9461cae2dbf106e40572610c7c7f0320e5ddd14f3e",
    "kgateway-v2.5.2.tgz": "7d12cb3e35884982f17cfc568486a0bbb54ba475482808e7d770d779ae833541",
    "standard-install.yaml": "a557172e8348f758479e9ee4000bbbb4b4aa48302a6b73461823ea5349bad56d",
}
CONTROLLER = VERSION + "@sha256:3472720ce5a57321e5984edb3c94f821b83e2fcd53156e321c6ccad22c3366df"


def acquire(directory):
    for chart in ("kgateway-crds", "kgateway"):
        subprocess.run(
            [
                HELM,
                "pull",
                f"oci://cr.kgateway.dev/kgateway-dev/charts/{chart}",
                "--version",
                VERSION,
                "--destination",
                str(directory),
            ],
            check=True,
        )
    subprocess.run(
        [
            "curl",
            "-fsSL",
            "--max-time",
            "90",
            "-o",
            str(directory / "standard-install.yaml"),
            "https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.6.0/standard-install.yaml",
        ],
        check=True,
    )


def render(directory, chart):
    values = (
        {}
        if chart == "kgateway-crds"
        else {
            "discoveryNamespaceSelectors": [
                {
                    "matchExpressions": [
                        {
                            "key": "kubernetes.io/metadata.name",
                            "operator": "In",
                            "values": ["edge", "orders", "kgateway-system"],
                        }
                    ]
                }
            ],
            "controller": {"image": {"tag": CONTROLLER}, "service": {"type": "ClusterIP"}},
            "validation": {"level": "strict"},
        }
    )
    rendered = subprocess.check_output(
        [
            HELM,
            "template",
            chart,
            str(directory / f"{chart}-{VERSION}.tgz"),
            "-n",
            "kgateway-system",
            "--include-crds",
            "-f",
            "-",
        ],
        input=json.dumps(values),
        text=True,
    )
    return [o for o in yaml.safe_load_all(rendered) if o]


def resources():
    review.validate(json.loads(review.DEFAULT.read_text(), object_pairs_hook=review.unique_fields))
    require(HOST == review.INTERNAL, "unexpected host")
    gateway = (
        (HERE / "kgateway.tpl")
        .read_text()
        .replace("__PUBLIC_JWKS__", json.dumps(json.dumps(public_keys(new_key()))))
    )
    docs = list(yaml.safe_load_all(gateway))
    route = review.internal_route()
    route["spec"]["rules"][0]["filters"] = [
        {
            "type": "ExtensionRef",
            "extensionRef": {
                "group": "gateway.kgateway.dev",
                "kind": "TrafficPolicy",
                "name": "orders-test-jwt",
            },
        }
    ]
    return docs + [route]


def strict(schema):
    if "properties" in schema:
        schema.setdefault("additionalProperties", False)
        for prop in schema["properties"].values():
            strict(prop)
    if "items" in schema:
        strict(schema["items"])


def check(directory):
    for name, digest in DIGESTS.items():
        require(
            hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest,
            "unexpected digest for " + name,
        )
    charts = render(directory, "kgateway")
    (deployment,) = [o for o in charts if o["kind"] == "Deployment"]
    require(
        deployment["spec"]["template"]["spec"]["containers"][0]["image"]
        == "cr.kgateway.dev/kgateway-dev/kgateway:" + CONTROLLER,
        "controller image",
    )
    (service,) = [o for o in charts if o["kind"] == "Service"]
    require(
        service["spec"].get("type", "ClusterIP") == "ClusterIP"
        and not service["spec"].get("externalIPs"),
        "unsafe controller service",
    )
    secret_rules = [
        r
        for obj in charts
        if obj["kind"] == "ClusterRole"
        for r in obj["rules"]
        if "secrets" in r["resources"]
    ]
    require(
        any({"list", "watch"} <= set(r["verbs"]) for r in secret_rules),
        "upstream RBAC changed, review again",
    )
    schemas = {}
    crds = render(directory, "kgateway-crds")
    crds.extend(yaml.safe_load_all((directory / "standard-install.yaml").read_bytes()))
    for crd in crds:
        if crd and crd["kind"] == "CustomResourceDefinition":
            spec = crd["spec"]
            for version in spec["versions"]:
                if version["served"]:
                    schemas[(spec["group"] + "/" + version["name"], spec["names"]["kind"])] = (
                        version["schema"]["openAPIV3Schema"]
                    )
    docs = resources()
    for obj in docs:
        schema = schemas[(obj["apiVersion"], obj["kind"])]
        strict(schema)
        jsonschema.Draft7Validator(schema).validate(obj)
    params, gw, extension, policy, route = docs
    require(params["spec"]["kube"]["service"] == {"type": "ClusterIP"}, "unsafe proxy")
    (listener,) = gw["spec"]["listeners"]
    require(
        listener["hostname"] == HOST
        and listener["protocol"] == "HTTPS"
        and listener["tls"]["mode"] == "Terminate",
        "unexpected listener",
    )
    require(
        extension["spec"]["jwt"]["validationMode"] == "Strict"
        and policy["spec"]["jwtAuth"]["extensionRef"]["name"] == extension["metadata"]["name"],
        "JWT policy",
    )
    (rule,) = route["spec"]["rules"]
    require(
        rule["filters"][0]["extensionRef"]["name"] == policy["metadata"]["name"]
        and rule["matches"] == [{"method": "GET", "path": {"type": "Exact", "value": "/"}}]
        and rule["backendRefs"] == [{"name": "hello-world", "port": 80}],
        "route drift",
    )
    print("Verified both pinned kgateway charts and five sample objects against CRD schemas.")
    print("Installation blocked. Upstream controller requests cluster-wide Secret list/watch.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, help="pre-fetched pinned files for offline checking")
    args = parser.parse_args()
    if args.cache:
        check(args.cache)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            acquire(Path(tmp))
            check(Path(tmp))
