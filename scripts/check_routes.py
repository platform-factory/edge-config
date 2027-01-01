#!/usr/bin/env python3
"""Check the route files and where they sit.

Why it exists
-------------
Every file under external/<domain>/ becomes a public address in production.
The route chart in platform-config (fleet/route) has a closed schema that
refuses unknown fields. This check refuses most of the same mistakes on the pull
request, before merge, and adds the ones a schema cannot make because they compare
files: a host used twice, a folder that is not an approved domain, two routes
for one Service.

Production reads external/ only. The check also accepts internal/, for private
routes, but nothing publishes that folder today.

The rules, each with the id it reports
--------------------------------------
  [layout]       a route file is exactly <exposure>/<domain>/<name>.yaml, with
                 <exposure> external or internal: no file directly in a
                 folder, none deeper, no .yml, and no YAML file outside
                 .github/, scripts/ and tests/. Argo CD's pattern also matches
                 a deeper file, and would publish it. A .yml would be ignored
                 without a word. No links and no Git submodules: either can stop
                 Argo CD reading any route.
  [one-document] each route file is exactly one YAML mapping, with no key
                 written twice and no line that starts with %, which Argo CD's
                 YAML reader may refuse.
  [platform-key] the file has no top-level `exposure`, `domain` or `route`:
                 the platform takes those from the folder and the file name.
  [unknown-key]  its keys are host, service, port and optionally path.
  [required]     host, service and port are present.
  [name]         the file's name (without .yaml) follows the host grammar,
                 because it becomes part of an Application and an HTTPRoute
                 name.
  [domain]       the folder names an approved domain: one with a domain.yaml in
                 platform-factory/platform-domains. Under external/, the domain
                 may run in production, or nothing would publish the route.
  [host]         host matches ^[a-z][a-z0-9-]{0,30}[a-z0-9]$.
  [service]      service is <service> or <service>--<workload>, at most 51
                 characters, as the route chart asks.
  [port]         port is an integer from 1 to 65535 (not 80.5, not "80").
  [path]         path, if present, is a prefix: it starts with / .
  [host-unique]  no host appears twice anywhere in the repo, in either folder.
  [service-unique]  no two external routes in one domain name the same
                 service: GKE attaches one GCPBackendPolicy to a Service.
  [application]  no two external routes give one Argo CD Application name, which
                 is edge-<domain>-<name>.

How to run it
-------------
  python3 scripts/check_routes.py --domains ../platform-domains  # this repo
  python3 scripts/check_routes.py --self-test                    # the fixtures in
                                                                 # tests/check-fixtures/
"""

import argparse
import pathlib
import re
import sys
import tempfile

import yaml

EXPOSURES = ("external", "internal")
# Folders that hold no route. Every other YAML file in the repo is refused, so
# a route filed in the wrong place cannot go unread.
NON_ROUTE_DIRS = {".git", ".github", "scripts", "tests"}
# Used with fullmatch: a $ would also accept a newline at the end.
HOST_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,30}[a-z0-9]")
SERVICE_PATTERN = re.compile(r"(?=.{1,51}$)[a-z][a-z0-9]*(-[a-z0-9]+)*(--[a-z][a-z0-9]*(-[a-z0-9]+)*)?")
PATH_PATTERN = re.compile(r"/[A-Za-z0-9._~/-]*")
KEYS = {"host", "service", "port", "path"}
REQUIRED = ["host", "service", "port"]
PLATFORM_KEYS = {"exposure", "domain", "route"}

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = REPO_ROOT / "tests" / "check-fixtures"


class NoRepeatedKeys(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(key) for key, _ in node.value]
        if len(keys) != len(set(keys)):
            raise yaml.YAMLError("a key is written twice")
        return super().construct_mapping(node, deep)


def approved(platform_domains):
    """{domain: the environments it may run in}, from a checkout of platform-factory/platform-domains."""
    files = (platform_domains / "domains").glob("*/domain.yaml")
    return {f.parent.name: yaml.safe_load(f.read_text())["environments"] for f in files}


def is_yaml(path):
    """By name, not by suffix: Python sees no suffix in a file called just ".yaml", Argo CD does."""
    return path.name.lower().endswith((".yaml", ".yml"))


def check_repo(repo, domains):
    """Check one checkout. Returns a list of (rule, message); empty means it passes.

    `domains` is what approved() returns.
    """
    problems = []
    routes = []  # (exposure, domain, name, parsed mapping)
    for path in sorted(repo.rglob("*")):
        parts = path.relative_to(repo).parts
        where = "/".join(parts)
        if parts[0] == ".git":
            continue
        if path.is_symlink():
            problems.append(("layout", f"{where}: links are not allowed"))
            continue
        if where == ".gitmodules":
            problems.append(("layout", f"{where}: Git submodules are not allowed"))
            continue
        if parts[0] in NON_ROUTE_DIRS or not is_yaml(path):
            continue
        if parts[0] not in EXPOSURES:
            problems.append(("layout", f"{where}: a route file belongs in external/<domain>/ or internal/<domain>/; no other folder holds YAML"))
            continue
        if len(parts) != 3 or path.suffix != ".yaml" or not path.is_file():
            problems.append((
                "layout",
                f"{where}: a route file is exactly {parts[0]}/<domain>/<name>.yaml (no file directly in {parts[0]}/, none deeper, no .yml)",
            ))
            continue
        exposure, domain, _ = parts
        name = path.stem
        mapping, file_problems = read_route(path, where)
        problems += file_problems
        if not HOST_PATTERN.fullmatch(name):
            problems.append(("name", f"{where}: the file name {name!r} must follow the host grammar ^[a-z][a-z0-9-]{{0,30}}[a-z0-9]$"))
        if domain not in domains:
            problems.append(("domain", f"{where}: {domain!r} is not an approved domain in platform-factory/platform-domains"))
        elif exposure == "external" and "production" not in domains[domain]:
            problems.append(("domain", f"{where}: {domain} may not run in production, so nothing would publish this route"))
        if mapping is not None:
            problems += check_route(mapping, where)
            routes.append((exposure, domain, name, mapping, where))

    problems += check_uniqueness(routes)
    return problems


def read_route(path, where):
    try:
        text = path.read_text()
        if any(isinstance(token, yaml.DirectiveToken) for token in yaml.scan(text)):
            raise yaml.YAMLError("a line may not start with %")
        documents = list(yaml.load_all(text, NoRepeatedKeys))
    except (yaml.YAMLError, ValueError, TypeError, RecursionError) as error:
        return None, [("one-document", f"{where}: does not parse as YAML: {error}")]
    if len(documents) != 1 or not isinstance(documents[0], dict):
        return None, [("one-document", f"{where}: must hold exactly one YAML mapping, found {len(documents)} document(s)")]
    return documents[0], []


def check_route(route, where):
    """Check the fields of one route file."""
    problems = []
    keys = {str(key) for key in route}
    for key in sorted(keys & PLATFORM_KEYS):
        problems.append((
            "platform-key",
            f"{where}: {key} is not a route field. The platform takes it from the folder and the file name, "
            "so a file cannot set it; to change it, move the file.",
        ))
    for key in sorted(keys - KEYS - PLATFORM_KEYS):
        problems.append(("unknown-key", f"{where}: {key} is not a route field; the fields are host, service, port and path"))
    for key in REQUIRED:
        if key not in route:
            problems.append(("required", f"{where}: {key} is required"))

    host = route.get("host")
    if "host" in route and not (isinstance(host, str) and HOST_PATTERN.fullmatch(host)):
        problems.append(("host", f"{where}: host {host!r} must match ^[a-z][a-z0-9-]{{0,30}}[a-z0-9]$ (a label, 2-32 characters, no dot)"))
    service = route.get("service")
    if "service" in route and not (isinstance(service, str) and SERVICE_PATTERN.fullmatch(service)):
        problems.append(("service", f"{where}: service {service!r} must be <service> or <service>--<workload>, at most 51 characters"))
    port = route.get("port")
    # bool is an int in Python; YAML `true` is not a port.
    if "port" in route and not (isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535):
        problems.append(("port", f"{where}: port {port!r} must be an integer from 1 to 65535"))
    if "path" in route:
        path = route["path"]
        if not (isinstance(path, str) and len(path) <= 128 and PATH_PATTERN.fullmatch(path)):
            problems.append(("path", f"{where}: path {path!r} must be a prefix starting with /"))
    return problems


def check_uniqueness(routes):
    problems = []
    seen_host = {}
    seen_service = {}
    seen_application = {}
    for exposure, domain, name, route, where in routes:
        host = route.get("host")
        if isinstance(host, str):
            if host in seen_host:
                problems.append((
                    "host-unique",
                    f"{where}: host {host!r} is already used by {seen_host[host]}. "
                    "A host may appear once in the repo, in either folder.",
                ))
            else:
                seen_host[host] = where
        application = f"edge-{domain}-{name}"
        if exposure == "external":
            if application in seen_application:
                problems.append(("application", f"{where}: Application {application} is already used by {seen_application[application]}"))
            else:
                seen_application[application] = where
        service = route.get("service")
        if exposure == "external" and isinstance(service, str):
            key = (domain, service)
            if key in seen_service:
                problems.append((
                    "service-unique",
                    f"{where}: service {service!r} is already named by external route {seen_service[key]}. "
                    "GKE attaches one GCPBackendPolicy to a Service.",
                ))
            else:
                seen_service[key] = where
    return problems


def self_test():
    """Run every fixture. Returns True if each behaved as expected.

    A check that has never been seen to fail is not evidence, so every must-fail
    fixture has to be refused, and by the rule its `expect` file names. The
    must-pass fixtures prove the rules do not refuse everything. The approved
    domains for all of them are in tests/check-fixtures/domains/.
    """
    domains = approved(FIXTURES)
    all_ok = True
    for kind in ("must-fail", "must-pass"):
        cases = sorted(p for p in (FIXTURES / kind).iterdir() if p.is_dir())
        if not cases:
            print(f"FAIL no {kind} fixtures found under {FIXTURES / kind}")
            all_ok = False
        for case in cases:
            rules = {rule for rule, _ in check_repo(case / "head", domains)}
            if kind == "must-fail":
                expected = (case / "expect").read_text().strip()
                if expected in rules:
                    print(f"ok   must-fail/{case.name}: refused by [{expected}]")
                else:
                    found = ", ".join(sorted(rules)) or "nothing; it passed"
                    print(f"FAIL must-fail/{case.name}: expected [{expected}], got {found}")
                    all_ok = False
            else:
                if not rules:
                    print(f"ok   must-pass/{case.name}: passed")
                else:
                    print(f"FAIL must-pass/{case.name}: refused by {', '.join(sorted(rules))}")
                    all_ok = False

    # Made here, because this repository may not hold a link or a submodule, and some
    # computers cannot hold a file name with a newline.
    for label, name in (("a link", "external"), ("a Git submodule", ".gitmodules")):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / name
            path.symlink_to("/etc") if label == "a link" else path.write_text("")
            ok = [rule for rule, _ in check_repo(path.parent, domains)] == ["layout"]
        all_ok = all_ok and ok
        print("ok  " if ok else "FAIL", f"{label}: refused by [layout]")
    return all_ok


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--domains", type=pathlib.Path, help="a checkout of platform-factory/platform-domains")
    parser.add_argument("--self-test", action="store_true", help="run the fixtures instead of checking the repo")
    args = parser.parse_args()

    if args.self_test:
        sys.exit(0 if self_test() else 1)
    if args.domains is None:
        parser.error("--domains is required unless --self-test is given")

    problems = check_repo(REPO_ROOT, approved(args.domains))
    for rule, message in problems:
        # GitHub shows ::error lines as annotations on the pull request.
        print(f"::error::[{rule}] {message}")
    if not problems:
        print("ok   every route file passes")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
