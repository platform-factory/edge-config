# Run kgateway in a disposable local cluster

Use this integration test to exercise the real kgateway controller and its Envoy proxy. The [shared development test](README.md) uses standalone Envoy. The [upstream kgateway chart](https://github.com/kgateway-dev/kgateway/blob/v2.5.2/install/helm/kgateway/templates/role.yaml) requests cluster-wide Secret access. Run it only in the isolated test cluster created by [kind_check.py](kind_check.py).

## Run

Use a trusted local Docker daemon over a Unix socket on macOS or Linux with amd64 or arm64, kubectl, Helm 3, curl, Python 3.11+, PyYAML, cryptography, PyJWT and jsonschema. Set `HELM` to the Helm executable path if needed. Run from the edge-config repository root.

```sh
python3 -B -m unittest discover -s fleet/private -p test_kind_guards.py -v
python3 -B fleet/private/kind_check.py
```

The script accepts no cluster name, kubeconfig or context argument. It checks the Docker endpoint and gives child processes a new temporary home, Docker config and kubeconfig. It downloads and verifies [kind v0.33.0](https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0), the kgateway v2.5.2 controller and CRD Helm charts, and the [Gateway API v1.6.0 standard bundle](https://github.com/kubernetes-sigs/gateway-api/releases/tag/v1.6.0). To reuse the three chart and CRD downloads, supply the same `--cache DIRECTORY` as [check_kgateway.py](check_kgateway.py). The kind executable and container images still require registry or release access.

A new, randomly named Docker bridge separates each run. The experimental kind network override produces a warning. Kubernetes 1.36.4 runs in one privileged kind node. The script checks that only the API's loopback port is published, that it matches the generated kubeconfig and that no external auth plugin is configured. The test uses explicit context and kubeconfig arguments for every kubectl invocation.

## What runs

1. A synthetic Python responder listens inside `orders` on port 8080 behind the `hello-world` ClusterIP Service. It answers both GET and POST for any path so route denials can be attributed to the gateway.
2. The test creates the objects rendered by the verified Helm charts in the disposable cluster. It installs the [Gateway, GatewayParameters and JWT policy](kgateway.tpl) with a temporary public key. The [preview route](../review.py) receives a mandatory policy reference. A separate one-day TLS certificate protects the HTTPS listener. No shared workload or cloud credentials enter the cluster.
3. The test requires a programmed Gateway, an accepted HTTPRoute with resolved references, a digest-pinned data plane and ClusterIP services only. The client port-forwards on loopback and verifies the certificate and hostname.
4. Missing, wrongly signed, wrong-issuer, wrong-audience and expired tokens must return 401 or 403. Authenticated `POST /` and `GET /healthz` must return 404. Authenticated `GET /` must return 200 and `Hello, World!`.

These checks cover the local TLS, JWT and routing behavior. They do not establish private DNS, public ingress, WAF behavior, GKE policy enforcement or production identity integration.

## Cleanup

The script deletes the named kind cluster, its Docker network and the temporary directory on normal exit or test failure. Docker can retain its cached node image. If the machine stops or the process is forcibly killed, use the printed `pf-edge-…` name to locate that run's node and network. Verify ownership before removing any leftovers. Keep cleanup scoped to that run.
