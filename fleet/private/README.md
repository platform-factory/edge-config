# Private development edge test

[Standalone Envoy](envoy.tpl) terminates HTTPS for `hello-world.internal.dev.example.invalid`. The only backend is `orders/hello-world:80`, and only an authenticated `GET /` reaches it. The test installs no external listener, public DNS record, load balancer, NodePort, GatewayClass, controller, or Kubernetes role-based access control (RBAC) grant. The [route preview](../review.py) and the production route files remain separate.

This is a one-day smoke test with synthetic credentials. It has no public exposure, trusted production issuer, Cloud Armor, or automated certificate management. Traffic from Envoy to the backend uses HTTP.

The smoke client uses loopback port forwarding, so it exercises the proxy and the backend ingress exception. It doesn't test an ordinary in-cluster client or DNS publication.

## Why the controller stays offline

The [kgateway 2.5.2 command](https://github.com/kgateway-dev/kgateway/blob/v2.5.2/cmd/kgateway/main.go) starts a controller. Its [Secret informer](https://github.com/kgateway-dev/kgateway/blob/v2.5.2/pkg/pluginsdk/collections/collections.go) requests a cluster-wide watch. The [upstream chart](https://github.com/kgateway-dev/kgateway/blob/v2.5.2/install/helm/kgateway/templates/role.yaml) grants cluster-wide Secret `list` and `watch` permissions. Namespace discovery filters limit what the controller processes. They can't restrict its Kubernetes permissions to the TLS Secret.

The [`check_kgateway.py`](check_kgateway.py) script renders and inspects the two pinned Open Container Initiative (OCI) charts locally. It checks the [private Gateway parameters, HTTPS Gateway, and JSON Web Token (JWT) policy](kgateway.tpl) and the preview route against the kgateway and Gateway API 1.6.0 schemas. It reports the permissions conflict. The script has no controller install action. Schema checks don't execute admission rules or prove reconciliation.

Don't change or remove the Gateway API CustomResourceDefinitions (CRDs) that Google Kubernetes Engine (GKE) manages.

For a live controller test, [run kgateway in an isolated local kind cluster](kind.md). The test uses a synthetic Orders endpoint and removes the cluster after the checks.

## Validate locally

You need the following tools:

- Python 3.11 or later, with PyYAML, cryptography, PyJWT, and jsonschema
- Helm 3
- `curl`

If needed, set `HELM` to the absolute path of the Helm executable. From the repository root, check the Envoy chart, run the unit tests, and check the kgateway charts:

```bash
python3 -B fleet/private/gateway.py check
python3 -B -m unittest discover -s fleet/private -v
python3 -B fleet/private/check_kgateway.py
```

The first command renders a temporary Helm chart. The last command downloads pinned artifacts and checks their SHA-256 digests.

To work offline, add `--cache DIRECTORY` to the last command. Replace `DIRECTORY` with the path of a directory that contains `kgateway-v2.5.2.tgz`, `kgateway-crds-v2.5.2.tgz`, and the Gateway API v1.6.0 `standard-install.yaml`.

If Docker is available, validate the exact Envoy configuration and check authorization by using the image pinned in the chart:

```bash
TEST_ENVOY=1 python3 -B -m unittest discover -s fleet/private -v
```

Docker might need to pull the image. The container has no networking. The traffic test replaces upstream discovery with a loopback responder.

## Install the proxy in development

Use a cluster with the following:

- An unused `edge` namespace
- Enforced NetworkPolicy
- `kubectl` access
- The ability to pull the pinned Docker Hub image

> **Warning:** The installer writes private keys to the state directory, which you set with `--state`. Keep that directory private and outside Git. Never share the signing key, TLS private key, or generated tokens.

Confirm the development workload context and project ID independently. Set `DEV_CONTEXT` to the context and `DEV_PLATFORM_PROJECT` to the project ID. Then create a private directory and install the proxy:

```bash
PRIVATE_DIR=$(mktemp -d /tmp/pf-edge-state.XXXXXXXX)
python3 -B fleet/private/gateway.py install "$DEV_CONTEXT" "$DEV_PLATFORM_PROJECT" \
  --state "$PRIVATE_DIR/private"
```

Along with creating the `edge` namespace and the proxy resources, the installer does the following:

1. Checks the child Argo CD root, Orders project annotations, default ingress denial, and ready Hello World backend.
2. Generates an RSA signing key and a separate 24-hour self-signed TLS certificate.
3. Sends the TLS key to the API over standard input, creates an immutable Secret in `edge`, and removes the local TLS key on success.
4. Starts a loopback-only port forward, verifies the TLS hostname, and checks [Envoy JWT authentication](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/jwt_authn_filter). Missing, expired, wrongly signed, wrong-issuer, and wrong-audience credentials must fail. Authenticated `POST /` and `GET /healthz` requests must return `404`.
5. Adds the narrow ingress exception to `orders` only after those checks pass, and then verifies the authenticated greeting.

A failure can leave partial resources. Keep the state directory for a retry against the same cluster. The installer refuses to adopt unrelated resources. It doesn't repair drift or rotate credentials.

### Proxy restrictions

The following restrictions apply to the proxy and the `edge` namespace:

- The kubelet mounts only the TLS Secret. Envoy receives no Kubernetes service account token.
- The proxy runs as a non-root user with a read-only file system.
- The `edge` namespace forbids `LoadBalancer` and `NodePort` Services.
- Ingress allows TCP port `8443` from pods in the same namespace labeled `platform.thecloudgeek.io/edge-client=development`.
- Egress permits DNS and the selected Hello World pods on TCP port `8080`.

NetworkPolicy permissions are additive. Review existing exceptions independently.

### Repeat the checks

While the certificate remains valid, you can repeat the checks without changing cluster resources:

```bash
python3 -B fleet/private/gateway.py smoke "$DEV_CONTEXT" "$DEV_PLATFORM_PROJECT" \
  --state "$PRIVATE_DIR/private"
```

## Remove the proxy

Certificate expiry doesn't remove the proxy or network permissions. To remove them, follow these steps in order:

1. Verify ownership: compare the resource annotation `platform.thecloudgeek.io/private-edge-instance` with the second field in the local `binding` file.
2. In `orders`, remove the `hello-world-private-envoy` NetworkPolicy.
3. In `edge`, remove the `private-envoy` Deployment, Service, and ConfigMap.
4. In `edge`, remove the `private-envoy-tls` Secret, boundary policy, and quota.
5. Before you consider removing the namespace, check it for other resources.
6. After cleanup, destroy the local private test directory.
