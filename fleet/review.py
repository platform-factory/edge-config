#!/usr/bin/env python3
"""Review Hello World hostnames and optionally preview the internal HTTPRoute."""

import argparse
import json
from pathlib import Path
import sys


DEFAULT = Path(__file__).resolve().parent / "dev" / "hello-world.json"
INTERNAL = "hello-world.internal.dev.example.invalid"
PUBLIC = "hello-world.dev.example.invalid"
REQUIRED = {"jwt": "required", "tls": "required", "waf": "cloud-armor"}


def unique_fields(pairs):
    fields = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError(f"duplicate field {name!r}")
        fields[name] = value
    return fields


def validate(request):
    if not isinstance(request, dict) or set(request) != {
        "internalHostname", "publicHostname", "publicRequirements"
    }:
        raise ValueError("expected only internalHostname, publicHostname and publicRequirements")
    if request["internalHostname"] != INTERNAL or request["publicHostname"] != PUBLIC:
        raise ValueError(f"expected internal {INTERNAL} and public {PUBLIC}")
    if request["publicRequirements"] != REQUIRED:
        raise ValueError("public access requires JWT, TLS and Cloud Armor WAF")


def internal_route():
    return {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "HTTPRoute",
        "metadata": {"name": "hello-world-internal", "namespace": "orders"},
        "spec": {
            "parentRefs": [{
                "name": "kgateway-internal",
                "namespace": "edge",
                "sectionName": "https",
            }],
            "hostnames": [INTERNAL],
            "rules": [{
                "matches": [{"method": "GET", "path": {"type": "Exact", "value": "/"}}],
                "backendRefs": [{"name": "hello-world", "port": 80}],
            }],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("request", nargs="?", default=str(DEFAULT), help="JSON file or - for stdin")
    parser.add_argument("--confirm-internal-preview", action="store_true",
                        help="include the internal route in this report only")
    args = parser.parse_args()
    try:
        text = sys.stdin.read() if args.request == "-" else Path(args.request).read_text(encoding="utf-8")
        validate(json.loads(text, object_pairs_hook=unique_fields))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    preview = args.confirm_internal_preview
    # The report has no Kubernetes kind or apiVersion. It cannot be applied as a manifest.
    print(json.dumps({
        "mode": "review-only",
        "public": {"status": "blocked", "hostname": PUBLIC, "required": REQUIRED},
        "internal": {"status": "preview" if preview else "disabled", "hostname": INTERNAL},
        "routes": [internal_route()] if preview else [],
    }, indent=2))


if __name__ == "__main__":
    main()
