"""Exercise the real kgateway controller only in a disposable, local Docker kind cluster."""

import argparse
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import secrets
import select
import signal
import sys
import subprocess
import tempfile

import yaml

import check_kgateway as kg
import gateway as g

KIND_VERSION = "v0.33.0"
KIND = {
    "darwin-arm64": "0c8c7dbe5e23594a198b786c4bc13dacc101fa6196b0cb0b23a1ca44e61f4b4f",
    "darwin-amd64": "5a99f26f57246dc9319dd294803313197a0f34d33c525b3ea8b655db5916ece0",
    "linux-arm64": "20022bee6cfcd5086cb7234d218e3454e6090022f2a8f55d1fa7fcf42c3867a2",
    "linux-amd64": "aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d",
}
NODE = (
    "kindest/node:v1.36.4@sha256:099e049362a1526b2db71494e1947aae99bd16290d7c895f2b7ea312e3cbfaed"
)
BACKEND = "docker.io/library/python:3.13-slim@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3"
GATEWAY = "kgateway-internal"
HANDLER = """
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
class Hello(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'Hello, World!')
    do_POST = do_GET
ThreadingHTTPServer(('0.0.0.0', 8080), Hello).serve_forever()
"""


def run(*cmd, data=None, timeout=180):
    return subprocess.run(
        cmd, input=data, text=True, check=True, stdout=subprocess.PIPE, timeout=timeout
    ).stdout.strip()


def isolate(tmp, name):
    # Resolve only the local socket, then discard all host config and credential settings.
    sock = os.environ.get("DOCKER_HOST") or run(
        "docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    )
    g.require(
        sock.startswith("unix:///") and Path(sock[7:]).is_socket(), "local Docker socket required"
    )
    path = os.environ["PATH"]
    os.environ.clear()
    os.environ.update(
        PATH=path,
        HOME=str(tmp),
        TMPDIR=str(tmp),
        DOCKER_HOST=sock,
        DOCKER_CONFIG=str(tmp / "docker"),
        KUBECONFIG=str(tmp / "cluster.conf"),
        KIND_EXPERIMENTAL_PROVIDER="docker",
        KIND_EXPERIMENTAL_DOCKER_NETWORK=name,
    )


def download_kind(tmp):
    arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine(), platform.machine())
    target = platform.system().lower() + "-" + arch
    g.require(target in KIND, "unsupported kind platform")
    path = tmp / "kind"
    run(
        "curl",
        "--disable",
        "-fsSL",
        "--max-time",
        "90",
        "-o",
        str(path),
        f"https://github.com/kubernetes-sigs/kind/releases/download/{KIND_VERSION}/kind-{target}",
    )
    g.require(hashlib.sha256(path.read_bytes()).hexdigest() == KIND[target], "kind checksum")
    path.chmod(0o700)
    return str(path)


def verify_target(config, name):
    g.require(re.fullmatch("pf-edge-[0-9a-f]{12}", name), "unexpected cluster name")
    expected = "kind-" + name
    cfg = yaml.safe_load(config.read_bytes())
    (cluster,) = cfg["clusters"]
    (context,) = cfg["contexts"]
    (user,) = cfg["users"]
    g.require(
        cfg["current-context"] == context["name"] == user["name"] == cluster["name"] == expected
        and context["context"]["cluster"] == context["context"]["user"] == expected,
        "unexpected local kubeconfig identity",
    )
    g.require(
        set(user["user"]) == {"client-certificate-data", "client-key-data"}
        and set(cluster["cluster"]) == {"certificate-authority-data", "server"},
        "unexpected auth or endpoint configuration",
    )
    binding = run("docker", "port", name + "-control-plane", "6443/tcp")
    g.require(
        re.fullmatch(r"127[.]0[.]0[.]1:[0-9]+", binding)
        and cluster["cluster"]["server"] == "https://" + binding,
        "API not bound to this kind node on loopback",
    )
    g.require(
        run("docker", "port", name + "-control-plane") == "6443/tcp -> " + binding,
        "unexpected published node ports",
    )
    return ["kubectl", "--kubeconfig", str(config), "--context", expected]


@contextlib.contextmanager
def cluster(tmp, name):
    kind = download_kind(tmp)
    cfg = tmp / "cluster.conf"
    node = name + "-control-plane"
    g.require(name not in run(kind, "get", "clusters").splitlines(), "name already in use")
    network = run("docker", "network", "create", "--driver", "bridge", name)
    config = {
        "kind": "Cluster",
        "apiVersion": "kind.x-k8s.io/v1alpha4",
        "networking": {"apiServerAddress": "127.0.0.1", "apiServerPort": 0},
        "nodes": [{"role": "control-plane", "image": NODE}],
    }
    args = ["cluster", "--name", name, "--kubeconfig", str(cfg)]
    try:
        run(
            kind,
            "create",
            *args,
            "--config",
            "-",
            "--wait",
            "140s",
            data=json.dumps(config),
            timeout=360,
        )
        k = verify_target(cfg, name)
        g.require(run(*k, "get", "nodes", "-o", "name") == "node/" + node, "unexpected node")
        yield k
    finally:
        run(kind, "delete", *args)
        run("docker", "network", "rm", network)
        g.require(
            not run("docker", "ps", "-aq", "--filter", "label=io.x-k8s.kind.cluster=" + name),
            "disposable kind container still exists",
        )
        print("Deleted isolated cluster and bridge.", flush=True)


def obj(kind, name, namespace=None, spec=None, api="v1"):
    meta = {"name": name}
    if namespace:
        meta["namespace"] = namespace
    result = {"apiVersion": api, "kind": kind, "metadata": meta}
    if spec is not None:
        result["spec"] = spec
    return result


def create(k, *docs):
    run(
        *k,
        "create",
        "-f",
        "-",
        data=json.dumps({"apiVersion": "v1", "kind": "List", "items": docs}),
    )


def backend(k):
    selector = {"app.kubernetes.io/name": "hello-world"}
    create(
        k,
        obj(
            "NetworkPolicy",
            "gateway-only",
            "orders",
            {
                "podSelector": {"matchLabels": selector},
                "policyTypes": ["Ingress"],
                "ingress": [
                    {
                        "from": [
                            {
                                "namespaceSelector": {
                                    "matchLabels": {"kubernetes.io/metadata.name": "edge"}
                                },
                                "podSelector": {
                                    "matchLabels": {
                                        "gateway.networking.k8s.io/gateway-name": GATEWAY
                                    }
                                },
                            }
                        ],
                        "ports": [{"protocol": "TCP", "port": 8080}],
                    }
                ],
            },
            "networking.k8s.io/v1",
        ),
        obj(
            "Service",
            "hello-world",
            "orders",
            {
                "type": "ClusterIP",
                "selector": selector,
                "ports": [{"port": 80, "targetPort": 8080, "name": "http"}],
            },
        ),
        obj(
            "Deployment",
            "hello-world",
            "orders",
            {
                "replicas": 1,
                "selector": {"matchLabels": selector},
                "template": {
                    "metadata": {"labels": selector},
                    "spec": {
                        "automountServiceAccountToken": False,
                        "securityContext": {
                            "runAsNonRoot": True,
                            "runAsUser": 65532,
                            "seccompProfile": {"type": "RuntimeDefault"},
                        },
                        "containers": [
                            {
                                "name": "hello",
                                "image": BACKEND,
                                "command": ["python3", "-B", "-c", HANDLER],
                                "readinessProbe": {"tcpSocket": {"port": 8080}},
                                "securityContext": {
                                    "allowPrivilegeEscalation": False,
                                    "readOnlyRootFilesystem": True,
                                    "capabilities": {"drop": ["ALL"]},
                                },
                            }
                        ],
                    },
                },
            },
            "apps/v1",
        ),
    )


def install(k, files, tmp):
    for ns in ("orders", "edge", "kgateway-system"):
        create(k, obj("Namespace", ns))
        create(
            k,
            obj(
                "ResourceQuota",
                "private-only",
                ns,
                {"hard": {"services.nodeports": "0", "services.loadbalancers": "0"}},
            ),
        )
    backend(k)
    run(*k, "create", "-f", str(files / "standard-install.yaml"))
    create(k, *kg.render(files, "kgateway-crds"))
    run(*k, "wait", "--for=condition=Established", "crd", "--all", "--timeout=90s")
    # Install the exact objects reviewed by the offline Helm chart checks.
    create(k, *kg.render(files, "kgateway"))
    print("Waiting for kgateway and the synthetic Orders backend.", flush=True)
    for ns, name in (("kgateway-system", "kgateway"), ("orders", "hello-world")):
        run(*k, "-n", ns, "rollout", "status", "deployment/" + name, "--timeout=145s")
    key = g.new_key()
    cert = g.certificate(key)
    (tmp / "tls.crt").write_bytes(cert)
    secret = obj("Secret", "kgateway-test-tls", "edge")
    secret.update(
        type="kubernetes.io/tls",
        data={
            "tls.crt": base64.b64encode(cert).decode(),
            "tls.key": base64.b64encode(g.private(key)).decode(),
        },
    )
    subprocess.run(
        [*k, "create", "-f", "-"],
        input=json.dumps(secret),
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=30,
    )
    signer = g.new_key()
    params, gateway, extension, policy, route = kg.resources()
    extension["spec"]["jwt"]["providers"][0]["jwks"]["local"]["inline"] = json.dumps(
        g.public_keys(signer)
    )
    create(k, params, extension, policy, gateway, route)
    print("Waiting for TLS Gateway and HTTPRoute acceptance.", flush=True)
    run(
        *k,
        "-n",
        "edge",
        "wait",
        "--for=condition=Programmed",
        "gateway/" + GATEWAY,
        "--timeout=140s",
    )
    run(*k, "-n", "edge", "rollout", "status", "deployment/" + GATEWAY, "--timeout=90s")
    proxy = json.loads(run(*k, "-n", "edge", "get", "deploy", GATEWAY, "-o", "json"))
    digest = params["spec"]["kube"]["envoyContainer"]["image"]["digest"]
    g.require(
        any(
            c["image"].endswith("@" + digest)
            for c in proxy["spec"]["template"]["spec"]["containers"]
        ),
        "unverified data plane image",
    )
    status = json.loads(
        run(*k, "-n", "orders", "get", "httproute", "hello-world-internal", "-o", "json")
    )
    (parent,) = status["status"]["parents"]
    conditions = {c["type"]: c["status"] for c in parent["conditions"]}
    g.require(
        conditions.get("Accepted") == "True" and conditions.get("ResolvedRefs") == "True",
        "HTTPRoute not accepted",
    )
    services = json.loads(run(*k, "get", "services", "-A", "-o", "json"))["items"]
    g.require(
        all(
            s["spec"]["type"] == "ClusterIP" and not s["spec"].get("externalIPs") for s in services
        ),
        "unexpected service exposure",
    )
    print(
        "Gateway programmed, HTTPRoute accepted and resolved. All services are ClusterIP.",
        flush=True,
    )
    return signer


def probe(k, tmp, signer):
    cmd = [*k, "-n", "edge", "port-forward", "--address=127.0.0.1", "service/" + GATEWAY, ":8443"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
    try:
        g.require(select.select([proc.stdout], [], [], 40)[0], "port-forward timeout")
        port = int(re.search(r"127[.]0[.]0[.]1:(\d+) ->", proc.stdout.readline())[1])
        tls = g.client_tls(tmp / "tls.crt")
        good = g.token(signer)
        for case, token, method, path, expected in (
            ("missing", None, "GET", "/", (401, 403)),
            ("signature", g.token(g.new_key()), "GET", "/", (401, 403)),
            ("issuer", g.token(signer, iss="bad"), "GET", "/", (401, 403)),
            ("audience", g.token(signer, aud="bad"), "GET", "/", (401, 403)),
            ("expired", g.token(signer, exp=1), "GET", "/", (401, 403)),
            ("method", good, "POST", "/", (404,)),
            ("path", good, "GET", "/healthz", (404,)),
            ("valid", good, "GET", "/", (200,)),
        ):
            status, body = g.request(tls, port, method, path, token)
            print(case, status, flush=True)
            g.require(status in expected, "unexpected " + case + " response")
            if case == "valid":
                g.require(body == b"Hello, World!", "unexpected backend")
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cache", type=Path, help="local chart and Gateway API downloads checked by digest"
    )
    args = parser.parse_args()
    os.umask(0o077)
    name = "pf-edge-" + secrets.token_hex(6)
    with tempfile.TemporaryDirectory(prefix="pf-edge-") as directory:
        tmp = Path(directory)
        isolate(tmp, name)
        files = args.cache or tmp
        if not args.cache:
            kg.acquire(files)
        with contextlib.redirect_stdout(io.StringIO()):
            kg.check(files)
        print("Pinned charts verified. Cluster-wide Secret access is confined to disposable kind.")
        print("Starting disposable local cluster", name, flush=True)
        with cluster(tmp, name) as k:
            try:
                signer = install(k, files, tmp)
                probe(k, tmp, signer)
            except Exception:
                subprocess.run([*k, "get", "pods,gateways,httproutes,services", "-A"], timeout=15)
                subprocess.run(
                    [*k, "get", "events", "-A", "--field-selector", "type=Warning"], timeout=15
                )
                raise


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    main()
