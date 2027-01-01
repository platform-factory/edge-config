# edge-config

This repository decides which services have a public web address. Only production can be public. Development and staging have no public entry point.

Every public address has the following two checks. A route file can't turn off either one.

1. Cloudflare asks visitors to sign in. Its rule is configured to admit members of this project's Cloudflare account.
2. The gateway requires a client certificate signed by the authority dedicated to this installation. Keep the private key protected. Anyone presenting a valid certificate can pass this check.

In the [December 28, 2026, sign-in test](https://github.com/platform-factory/platform-factory/blob/main/docs/build-log/sign-in-page.md), signed-out visitors reached the sign-in page. The gateway rejected direct connections without a trusted certificate. The team didn't test a signed-in visitor from outside the account. The [additional address check](https://github.com/platform-factory/platform-factory/blob/main/docs/design/workload-delivery.md#public-addresses) only logs mismatches.

Keep the sign-in page on until we decide to open a service. The certificate check stays on. For more information about the design, see the architecture decision record (ADR) [ADR-0029 · Cloudflare in front of production](https://github.com/platform-factory/platform-factory/blob/main/docs/adr/0029-cloudflare-in-front-of-production.md).

## Give a service a public address

Add one file, `external/DOMAIN/NAME.yaml`. Replace the following:

- `DOMAIN`: the approved domain that owns the service
- `NAME`: a name for the route

For example, Hello World has the following route file, [`external/orders/hello-world.yaml`](external/orders/hello-world.yaml):

```yaml
host: hello-world
service: hello-world
port: 80
```

The file has the following fields:

- `host`: the first part of the public address
- `service`: the name of the Kubernetes Service
- `port`: the port of the Service
- `path`: an optional field that limits the route to one path prefix

After the merge, Argo CD in the production cluster publishes the service at `https://HOST.juniperbaylabs.com`, where `HOST` is the value of `host`. Juniper Bay Labs is a made-up company. Every address uses HTTPS and the web firewall, and a route file can't turn either off. The service must answer `GET /healthz`.

If the folder isn't an [approved domain](https://github.com/platform-factory/platform-domains/tree/main/domains), the pull request check fails and the cluster ignores the file.

To take the address down, remove the file.

### Resources behind the address

The [route chart](https://github.com/platform-factory/platform-config/tree/main/fleet/route) turns the file into Kubernetes resources. The [`platform-network` repository](https://github.com/platform-factory/platform-network/blob/main/prod/edge.yaml) lists the address, certificate, and firewall, and the [`platform-management` repository](https://github.com/platform-factory/platform-management#public-web-addresses) applies them. The Cloudflare settings are made by hand and aren't in Git.

### Approval for route changes

> **Caution:** The approval rule is off. Until it's back on, anyone who can merge here can put a production service behind the sign-in page without a second person's approval.

Changes under `external/` and `.github/` normally need the `security` team's approval. The rule was turned off on December 26, 2026, because that team has one member, who can't approve their own pull request. When a second person joins, turn it on by using the [last recorded rule](https://github.com/platform-factory/.github/blob/main/rulesets/edge-config/20261111T215153Z-10-after-workflow-reviewers.json).

## What the check refuses

The `main-protection` ruleset requires the `route files` check to pass on every pull request. It also blocks force pushes and the deletion of `main`.

The check refuses any of the following:

- A YAML file anywhere but `external/DOMAIN/NAME.yaml` or `internal/DOMAIN/NAME.yaml`, or one ending in `.yml`. The check skips `.github/`, `scripts/`, and `tests/`.
- A symbolic link or a Git submodule.
- A folder that isn't an approved domain, or a folder in `external/` whose domain can't run in production.
- A file that isn't exactly one YAML mapping, has a key written twice, or has a line that starts with `%`.
- A missing `host`, `service`, or `port`, or any key other than those and `path`.
- A filename or `host` that isn't 2 to 32 lowercase letters, digits, and hyphens, starting with a letter and not ending with a hyphen. The `.yaml` extension doesn't count.
- A `service` that isn't `SERVICE` or `SERVICE--WORKLOAD`, or is longer than 51 characters.
- A `port` that isn't a whole number from 1 to 65535, or a `path` that doesn't start with `/`, is longer than 128 characters, or contains anything but letters, digits, and `.`, `_`, `~`, `/`, and `-`.
- A `host` used twice anywhere in this repository.
- Two public routes in one domain that name the same Service.
- Two public routes whose domain and filename join to the same name, such as `orders-a/b.yaml` and `orders/a-b.yaml`.

Nothing publishes the `internal/` folder. It's reserved for private routes.

On a pull request, the copy of the check on `main` runs too. To change a rule, merge the rule first, and then the route that needs it.

The route chart checks each field again when Argo CD renders the file. For a service with several workloads, name one of them, such as `checkout--api`. The last three rules in the list compare files, so only this check makes them.

### Run the check locally

You need Python 3 and PyYAML. Clone `platform-domains` beside this repository, and then run the self-test and the check from the root of this repository:

```bash
python3 scripts/check_routes.py --self-test
python3 scripts/check_routes.py --domains ../platform-domains
```

The first command runs the [test cases](tests/check-fixtures). The check must refuse every bad route by the rule that the test case names, and every good route must pass. The second command checks the route files in this repository.

## Development tests

This repository has the following development tests:

- **Route preview:** the [development preview](fleet/) renders a proposed internal route.
- **Private test:** the [private test](fleet/private/) used standalone Envoy with synthetic credentials. It forwarded an authenticated `GET /` to the private Hello World service in Orders without public DNS or a load balancer. The [operator removed the proxy](https://github.com/platform-factory/platform-factory/blob/main/docs/build-log/development-pilot.md#private-traffic) and test certificate afterward.
- **Controller trial:** the [kgateway trial](fleet/private/kind.md) used a disposable local cluster and a synthetic backend. The private test kept that controller off shared Google Kubernetes Engine (GKE). For more information, see [Why the controller stays offline](fleet/private/README.md#why-the-controller-stays-offline).

For more information about the controls that apply to a workload, see [Who can change what](https://github.com/platform-factory/platform-factory/blob/main/docs/security.md).

[Platform Factory](https://github.com/platform-factory/platform-factory) · [Apache 2.0](LICENSE) · [Attribution](NOTICE) · [Citation](CITATION.cff)
