# Private development edge test

[Standalone Envoy](envoy.tpl) terminates HTTPS for `hello-world.internal.dev.example.invalid`. The only backend is `orders/hello-world:80` and only an authenticated `GET /` reaches it. No external listener, public DNS record, load balancer, NodePort, GatewayClass, Kubernetes RBAC grant or controller is installed. The [existing preview](../review.py) and the production route files remain separate.

This is a one-day smoke test with synthetic credentials. It has no public exposure, trusted production issuer, Cloud Armor or automated certificate management. Traffic from Envoy to the backend uses HTTP. The smoke client uses loopback port forwarding, so it exercises the proxy and the backend ingress exception. It does not test an ordinary in-cluster client or DNS publication.

## Why the controller stays offline

The [kgateway 2.5.2 command](https://github.com/kgateway-dev/kgateway/blob/v2.5.2/cmd/kgateway/main.go) starts a controller. Its [Secret informer](https://github.com/kgateway-dev/kgateway/blob/v2.5.2/pkg/pluginsdk/collections/collections.go) requests a cluster-wide watch. The [upstream chart](https://github.com/kgateway-dev/kgateway/blob/v2.5.2/install/helm/kgateway/templates/role.yaml) grants cluster-wide Secret list and watch permissions. Namespace discovery filters limit what the controller processes. They cannot restrict its Kubernetes permissions to the TLS Secret.

[check_kgateway.py](check_kgateway.py) renders and inspects the two pinned OCI charts locally. It checks [private Gateway parameters, an HTTPS Gateway and JWT policy](kgateway.tpl) and the preview route against the kgateway and Gateway API 1.6.0 schemas. It reports the permissions conflict. There is no controller install action. Schema checks do not execute admission rules or prove reconciliation. Keep GKE-managed Gateway API CRDs intact.

For a live controller test, [run kgateway in an isolated local kind cluster](kind.md). The test uses a synthetic Orders endpoint and removes the cluster after the checks.

## Validate locally

Use Python 3.11+, PyYAML, cryptography, PyJWT, jsonschema, Helm 3 and curl. Set `HELM` to an absolute Helm executable path if needed. Run from the repository root.

```sh
python3 -B fleet/private/gateway.py check
python3 -B -m unittest discover -s fleet/private -v
python3 -B fleet/private/check_kgateway.py
```

The first command renders a temporary Helm chart. The last command downloads pinned artifacts and checks their SHA-256 digests. To work offline, provide `--cache DIRECTORY` containing `kgateway-v2.5.2.tgz`, `kgateway-crds-v2.5.2.tgz` and the Gateway API v1.6.0 `standard-install.yaml`.

With Docker available, run the following to validate the exact Envoy configuration and check authorization using the image pinned in the chart. Docker may need to pull the image. The container has networking disabled. The traffic test replaces upstream discovery with a loopback responder.

```sh
TEST_ENVOY=1 python3 -B -m unittest discover -s fleet/private -v
```

## Opt in on development

Confirm the development workload context and project ID independently. Set `DEV_CONTEXT` and `DEV_PLATFORM_PROJECT` accordingly. The installer checks the child Argo CD root, Orders project annotations, default ingress denial and ready Hello World backend. Use a cluster with an unused `edge` namespace, enforced NetworkPolicy, kubectl access and the ability to pull the pinned Docker Hub image.

```sh
PRIVATE_DIR=$(mktemp -d /tmp/pf-edge-state.XXXXXXXX)
python3 -B fleet/private/gateway.py install "$DEV_CONTEXT" "$DEV_PLATFORM_PROJECT" \
  --state "$PRIVATE_DIR/private"
```

- Keep that directory private and outside Git. The install command generates an RSA signing key and a separate 24-hour self-signed TLS certificate. It sends the TLS key to the API over stdin, creates an immutable Secret in `edge` and removes the local TLS key on success. The kubelet mounts only that Secret. Envoy receives no Kubernetes service account token.
- The proxy runs as a non-root user with a read-only filesystem. The `edge` namespace forbids LoadBalancer and NodePort services. Ingress allows TCP 8443 from pods in the same namespace labeled `platform.thecloudgeek.io/edge-client=development`. Egress permits DNS and the selected Hello World pods on TCP 8080. NetworkPolicy permissions are additive. Review existing exceptions independently.
- The installer starts a loopback-only port-forward, verifies the TLS hostname and checks [Envoy JWT authentication](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/jwt_authn_filter). Missing, expired, wrongly signed or wrong-issuer or wrong-audience credentials must fail. Authenticated `POST /` and `GET /healthz` must return 404. Only then does the installer add the narrow ingress exception to `orders` and verify the authenticated greeting.
- A failure can leave partial resources. Keep the state directory for a retry against the same cluster. The installer refuses to adopt unrelated resources. It does not repair drift or rotate credentials. Never share the signer, TLS private key or generated tokens.

Repeat the checks without changing cluster resources while the certificate remains valid.

```sh
python3 -B fleet/private/gateway.py smoke "$DEV_CONTEXT" "$DEV_PLATFORM_PROJECT" \
  --state "$PRIVATE_DIR/private"
```

## Retirement

Certificate expiry does not remove the proxy or network permissions. Compare the resource annotation `platform.thecloudgeek.io/private-edge-instance` with the second field in the local `binding` file. After verifying ownership, remove the `hello-world-private-envoy` NetworkPolicy in Orders first. Remove the `private-envoy` Deployment, Service and ConfigMap, then the `private-envoy-tls` Secret, boundary policy and quota in `edge`. Check for other resources before considering namespace removal. Destroy the local private test directory after cleanup.
