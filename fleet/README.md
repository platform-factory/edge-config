# Review a development route

Use this page for the offline route preview. For the separate development experiment with HTTPS and JSON Web Tokens (JWTs), see [Private development edge test](private/). The shared development cluster used a standalone proxy with a test certificate. The [kgateway controller](private/kind.md) ran in a disposable local cluster. Both tests kept public access closed.

Hello World stays private in development. This offline tool checks the [Orders request](dev/hello-world.json)
and prints a JSON report. It has no network or deployment step. The default report
contains zero routes. The public route stays blocked in every mode.

## Run the preview

You need Python 3.9 or later. You don't need credentials. From the repository root,
print the default report, print the report with the internal route, and run the tests:

```bash
python3 fleet/review.py
python3 fleet/review.py --confirm-internal-preview
python3 -B -m unittest discover -s fleet/tests
```

The [sample report](tests/internal-review.json) includes the proposed internal
[HTTPRoute](https://gateway-api.sigs.k8s.io/reference/api-types/httproute/).
Confirmation applies to one preview. It grants no permission to deploy.

The route references the `https` listener on a proposed `edge/kgateway-internal`
Gateway. Only `GET /` matches. The target is the `hello-world` Service on port `80`
in `orders`. Health checks at `/healthz` stay off the route.

The only accepted names are `hello-world.internal.dev.example.invalid` and
`hello-world.dev.example.invalid`. Both are placeholders. Validation fails if you change
a hostname, weaken the public requirements, or add a backend override.

The request is JSON, so the `route files` check doesn't read it. That check covers
the YAML files that give production its public addresses. Run the development tests separately.

## Requirements for live traffic

The request only records requirements. The preview command creates no Gateway, listener, DNS record, certificate, policy, or Argo CD Application.

Before enabling traffic, platform owners need the following:

- A private kgateway installation
- Private DNS
- A trusted certificate
- An HTTPS listener with [namespace restrictions](https://gateway-api.sigs.k8s.io/guides/multiple-ns/)
- A narrow ingress exception to the Orders network policy

Before enabling traffic, also verify routing and denial of unintended paths from both sides of the network boundary.

Public access also requires the following:

- Independent security review
- A protected delivery path
- Verified TLS
- [kgateway JWT validation](https://kgateway.dev/docs/envoy/latest/security/jwt/) with issuer and audience checks
- [Cloud Armor](https://docs.cloud.google.com/armor/docs/integrating-cloud-armor) on a supported load balancer with no direct bypass

Before publishing DNS, demonstrate rejection of missing and invalid tokens, and verify web application firewall (WAF) enforcement.
