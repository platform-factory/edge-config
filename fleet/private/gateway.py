"""Private development Envoy pilot. Never installs the kgateway controller."""

import argparse
import base64
from datetime import datetime, timedelta, timezone
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt
import yaml

HERE = Path(__file__).resolve().parent
HELM = os.environ.get("HELM", "helm")
HOST = "hello-world.internal.dev.example.invalid"
ISSUER = "https://issuer.dev.example.invalid"
AUDIENCE = "orders-hello-world"
NAME = "private-envoy"
OWNER = "platform.thecloudgeek.io/private-edge-instance"
IMAGE = "docker.io/envoyproxy/envoy:v1.40.2@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb"


def require(value, message):
    if not value:
        raise ValueError(message)


def new_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def private(key):
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def certificate(key):
    now = datetime.now(timezone.utc)
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, HOST)])
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
    )


def public_keys(key):
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {"keys": [dict(public, kid="development", alg="RS256", use="sig")]}


def render(jwks):
    # Legacy route CI reserves YAML filenames. Only a temporary chart contains YAML.
    with tempfile.TemporaryDirectory() as tmp:
        chart = Path(tmp)
        (chart / "templates").mkdir()
        (chart / "Chart.yaml").write_text("apiVersion: v2\nname: private-envoy\nversion: 0.1.0\n")
        shutil.copyfile(HERE / "envoy.tpl", chart / "templates/edge.yaml")
        output = subprocess.check_output(
            [HELM, "template", NAME, tmp, "-n", "edge", "-f", "-"],
            input=json.dumps({"jwks": jwks}),
            text=True,
        )
    docs = [o for o in yaml.safe_load_all(output) if o]
    result = {o["metadata"]["name"] + "/" + o["kind"]: o for o in docs}
    expected = {
        "no-public-services/ResourceQuota",
        "private-envoy-boundary/NetworkPolicy",
        NAME + "/ConfigMap",
        NAME + "/Deployment",
        NAME + "/Service",
        "hello-world-private-envoy/NetworkPolicy",
    }
    require(len(docs) == len(expected) and set(result) == expected, "unexpected objects")
    for key, obj in result.items():
        namespace = "orders" if key.startswith("hello-world-") else "edge"
        require(obj["metadata"]["namespace"] == namespace, "unexpected namespace")
    svc = result[NAME + "/Service"]["spec"]
    require(
        svc["type"] == "ClusterIP"
        and not svc.get("externalIPs")
        and svc["ports"] == [{"name": "https", "port": 8443, "targetPort": "https"}],
        "non-private service",
    )
    spec = result[NAME + "/Deployment"]["spec"]["template"]["spec"]
    require(
        spec["automountServiceAccountToken"] is False
        and [c["image"] for c in spec["containers"]] == [IMAGE],
        "unexpected proxy",
    )
    return result


def kube(context, *args, doc=None):
    # Never include manifest contents, API errors containing Secrets or JWTs in logs.
    result = subprocess.run(
        ["kubectl", "--context", context, "--request-timeout=60s", *args],
        input=json.dumps(doc) if doc else None,
        text=True,
        capture_output=True,
    )
    if result.returncode:
        if doc and doc["kind"] == "Secret":
            raise RuntimeError("TLS Secret creation failed. Check access and existing ownership.")
        raise RuntimeError(result.stderr.strip() or "kubectl failed")
    return result.stdout


def read(ctx, kind, name, namespace=None):
    args = ["-n", namespace] if namespace else []
    raw = kube(ctx, *args, "get", kind, name, "--ignore-not-found", "-o", "json")
    return json.loads(raw) if raw.strip() else None


def verify_target(ctx, project):
    require(
        ctx and re.fullmatch(r"[a-z][a-z0-9-]{1,13}[a-z0-9]-dev-platform", project),
        "supply a verified development workload context and platform project",
    )
    root = read(ctx, "applications.argoproj.io", "workload-root", "argocd")
    source = root["spec"]["source"]
    values = source["helm"]["valuesObject"]
    require(
        source["path"] == "fleet/dev"
        and source["repoURL"] == "https://github.com/platform-factory/platform-config.git"
        and values["environment"] == "development"
        and values["platformProjectId"] == project,
        "wrong child cluster",
    )
    ns = read(ctx, "namespace", "orders")["metadata"]
    require(
        ns["labels"]["platform.thecloudgeek.io/environment"] == "development"
        and ns["annotations"]["platform.thecloudgeek.io/platform-project"] == project
        and ns["annotations"]["platform.thecloudgeek.io/domain-project"]
        == project.removesuffix("platform") + "orders",
        "wrong domain",
    )
    deny = read(ctx, "networkpolicy", "deny-by-default", "orders")["spec"]
    require(
        deny["podSelector"] == {} and "Ingress" in deny["policyTypes"] and not deny.get("ingress"),
        "missing Orders ingress isolation",
    )
    svc = read(ctx, "service", "hello-world", "orders")["spec"]
    require(
        svc["type"] == "ClusterIP"
        and not svc.get("externalIPs")
        and svc["selector"] == {"app.kubernetes.io/name": "hello-world"}
        and [p["port"] for p in svc["ports"]] == [80],
        "unexpected Orders service",
    )
    require(
        read(ctx, "deployment", "hello-world", "orders")["status"].get("readyReplicas", 0) > 0,
        "no ready backend",
    )
    return ns["uid"]


def identity(path, uid, create):
    resolved = path.resolve()
    require(
        path.is_absolute()
        and not path.is_symlink()
        and not resolved.is_relative_to(HERE.parents[1])
        and not any((d / ".git").exists() for d in (resolved, *resolved.parents)),
        "use a private path outside Git",
    )
    if create and not path.exists():
        path.mkdir(mode=0o700)
        key = new_key()
        tls = new_key()
        (path / "tls.crt").write_bytes(certificate(tls))
        (path / "tls.key").write_bytes(private(tls))
        (path / "signer.pem").write_bytes(private(key))
        (path / "binding").write_text(uid + " " + secrets.token_hex(16))
    require(
        path.is_dir() and path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o077,
        "state must be an operator-owned private directory",
    )
    target, instance = (path / "binding").read_text().split()
    require(target == uid and re.fullmatch("[0-9a-f]{32}", instance), "state target mismatch")
    signer = serialization.load_pem_private_key((path / "signer.pem").read_bytes(), password=None)
    return instance, signer


def create_once(ctx, obj, instance):
    m = obj["metadata"]
    m.setdefault("annotations", {})[OWNER] = instance
    # Never read an existing TLS Secret. A collision causes create to fail.
    if obj["kind"] != "Secret":
        old = read(ctx, obj["kind"].lower(), m["name"], m.get("namespace"))
        if old:
            require(
                old["metadata"].get("annotations", {}).get(OWNER) == instance,
                "refusing to adopt existing " + m["name"],
            )
            return
    kube(ctx, "create", "-f", "-", doc=obj)
    print("Created", obj["kind"], m["name"], flush=True)


def install(ctx, state, instance, docs):
    create_once(
        ctx,
        {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {
                "name": "edge",
                "labels": {
                    "pod-security.kubernetes.io/enforce": "restricted",
                    "platform.thecloudgeek.io/environment": "development",
                },
            },
        },
        instance,
    )
    for key in ("no-public-services/ResourceQuota", "private-envoy-boundary/NetworkPolicy"):
        create_once(ctx, docs[key], instance)
    if (state / "tls.key").exists():
        encoded = {
            n: base64.b64encode((state / n).read_bytes()).decode() for n in ("tls.crt", "tls.key")
        }
        create_once(
            ctx,
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "type": "kubernetes.io/tls",
                "immutable": True,
                "metadata": {"name": "private-envoy-tls", "namespace": "edge"},
                "data": encoded,
            },
            instance,
        )
        (state / "tls.key").unlink()
    for kind in ("ConfigMap", "Service", "Deployment"):
        create_once(ctx, docs[NAME + "/" + kind], instance)


def token(signer, **claims):
    payload = {"iss": ISSUER, "aud": AUDIENCE, "exp": int(time.time()) + 120, **claims}
    return jwt.encode(payload, signer, algorithm="RS256", headers={"kid": "development"})


def client_tls(certificate_path):
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_verify_locations(cafile=str(certificate_path))
    return tls


def request(tls, port, method, path, bearer):
    auth = "Authorization: Bearer " + bearer + "\r\n" if bearer else ""
    message = f"{method} {path} HTTP/1.1\r\nHost: {HOST}\r\n{auth}Connection: close\r\n\r\n"
    with socket.create_connection(("127.0.0.1", port), timeout=8) as conn:
        with tls.wrap_socket(conn, server_hostname=HOST) as wrapped:
            wrapped.sendall(message.encode("ascii"))
            reply = http.client.HTTPResponse(wrapped)
            reply.begin()
            return reply.status, reply.read(4096).strip()


def smoke(ctx, state, signer, instance, allow):
    svc = read(ctx, "service", NAME, "edge")
    require(
        svc["metadata"]["annotations"].get(OWNER) == instance
        and svc["spec"]["type"] == "ClusterIP"
        and not svc["spec"].get("externalIPs")
        and not svc.get("status", {}).get("loadBalancer", {}).get("ingress"),
        "unexpected service",
    )
    kube(ctx, "-n", "edge", "rollout", "status", "deployment/" + NAME, "--timeout=180s")
    tls = client_tls(state / "tls.crt")
    proc = subprocess.Popen(
        [
            "kubectl",
            "--context",
            ctx,
            "-n",
            "edge",
            "port-forward",
            "--address=127.0.0.1",
            "service/" + NAME,
            ":8443",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        require(select.select([proc.stdout], [], [], 45)[0], "loopback port-forward timed out")
        line = proc.stdout.readline()
        match = re.search(r"127[.]0[.]0[.]1:(\d+) ->", line)
        require(match, "could not open loopback port-forward")
        port = int(match[1])
        good = token(signer)
        for test, bearer in (
            ("missing", None),
            ("signature", token(new_key())),
            ("issuer", token(signer, iss="wrong")),
            ("audience", token(signer, aud="wrong")),
            ("expired", token(signer, exp=int(time.time()) - 300)),
        ):
            status, _ = request(tls, port, "GET", "/", bearer)
            require(status in (401, 403), f"{test} token returned {status}")
            print(test, status, flush=True)
        for method, path in (("GET", "/healthz"), ("POST", "/")):
            status, _ = request(tls, port, method, path, good)
            require(status == 404, f"unexpected route {method} {path}: {status}")
            print(method, path, status, flush=True)
        if allow:
            create_once(ctx, allow, instance)
        for attempt in range(15):
            status, body = request(tls, port, "GET", "/", good)
            if status not in (503, 504):
                break
            time.sleep(2)
        require(
            status == 200 and body == b"Hello, World!", f"unexpected backend response ({status})"
        )
        print("Authenticated GET / returned Hello, World! over verified TLS.")
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("check")
    for name in ("install", "smoke"):
        command = actions.add_parser(name)
        command.add_argument("context")
        command.add_argument("project")
        command.add_argument("--state", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "check":
        print("Validated", len(render(public_keys(new_key()))), "local Envoy chart objects.")
        return
    ctx = args.context
    uid = verify_target(ctx, args.project)
    create = args.action == "install"
    instance, signer = identity(args.state, uid, create)
    allow = None
    if create:
        docs = render(public_keys(signer))
        install(ctx, args.state, instance, docs)
        allow = docs["hello-world-private-envoy/NetworkPolicy"]
    smoke(ctx, args.state, signer, instance, allow)


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        RuntimeError,
        OSError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(f"Private edge check stopped: {exc}")
