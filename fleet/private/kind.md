# Run kgateway in a disposable local cluster

Use this integration test to exercise the real kgateway controller and its Envoy proxy. The [shared development test](README.md) uses standalone Envoy.

> **Caution:** The [upstream kgateway chart](https://github.com/kgateway-dev/kgateway/blob/v2.5.2/install/helm/kgateway/templates/role.yaml) requests cluster-wide Secret access. Run it only in the isolated test cluster that [`kind_check.py`](kind_check.py) creates.

## Run the test

You need the following:

- macOS or Linux with amd64 or arm64
- A trusted local Docker daemon over a Unix socket
- `kubectl`, Helm 3, and `curl`
- Python 3.11 or later, with PyYAML, cryptography, PyJWT, and jsonschema

If needed, set `HELM` to the path of the Helm executable. From the root of the `edge-config` repository, run the guard tests and then the integration test:

```bash
python3 -B -m unittest discover -s fleet/private -p test_kind_guards.py -v
python3 -B fleet/private/kind_check.py
```

The integration test downloads and verifies the following:

- [kind v0.33.0](https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0)
- The Helm charts for the kgateway v2.5.2 controller and its CustomResourceDefinitions (CRDs)
- The [Gateway API v1.6.0 standard bundle](https://github.com/kubernetes-sigs/gateway-api/releases/tag/v1.6.0)

To reuse the three chart and CRD downloads, supply the same `--cache DIRECTORY` option as for [`check_kgateway.py`](check_kgateway.py). Replace `DIRECTORY` with the path of the directory that contains them. The kind executable and container images still require registry or release access.

## Cluster isolation

The script accepts no cluster name, kubeconfig, or context argument. It checks the Docker endpoint and gives child processes a new temporary home, Docker configuration, and kubeconfig.

A new, randomly named Docker bridge separates each run. The experimental kind network override produces a warning. Kubernetes 1.36.4 runs in one privileged kind node.

The script checks that only the API's loopback port is published, that it matches the generated kubeconfig, and that no external authentication plugin is configured. The test uses explicit context and kubeconfig arguments for every `kubectl` invocation.

## Test sequence

The test runs in the following order:

1. The script starts a synthetic Python responder inside `orders` on port `8080`, behind the `hello-world` `ClusterIP` Service. The responder answers both `GET` and `POST` for any path, so that route denials can be attributed to the gateway.
2. The script creates the objects rendered by the verified Helm charts in the disposable cluster. It installs the [Gateway, GatewayParameters, and JSON Web Token (JWT) policy](kgateway.tpl) with a temporary public key. The [preview route](../review.py) receives a mandatory policy reference. A separate one-day TLS certificate protects the HTTPS listener. No shared workload or cloud credentials enter the cluster.
3. The script requires a programmed Gateway, an accepted HTTPRoute with resolved references, a digest-pinned data plane, and only `ClusterIP` Services. The client forwards a port on loopback and verifies the certificate and hostname.
4. The client sends requests and checks the responses:
   - Requests with missing, wrongly signed, wrong-issuer, wrong-audience, and expired tokens must return `401` or `403`.
   - Authenticated `POST /` and `GET /healthz` requests must return `404`.
   - An authenticated `GET /` request must return `200` and `Hello, World!`.

These checks cover the local TLS, JWT, and routing behavior. They don't establish private DNS, public ingress, web application firewall (WAF) behavior, Google Kubernetes Engine (GKE) policy enforcement, or production identity integration.

## Cleanup

On normal exit or test failure, the script deletes the named kind cluster, its Docker network, and the temporary directory. Docker can retain its cached node image.

If the machine stops or the process is forcibly stopped, clean up by hand:

1. Use the printed name, which starts with `pf-edge-`, to locate that run's node and network.
2. Verify ownership.
3. Remove the leftovers from that run only.
