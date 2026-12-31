# edge-config

This repository decides which services have a public web address. Only production can be public. Development and staging have no public entry point.

A route file cannot turn off either of the two checks on a public address.

1. Cloudflare asks visitors to sign in. Its rule is configured to admit members of this project's Cloudflare account.
2. The gateway requires a client certificate signed by the authority dedicated to this installation. Keep the private key protected. Anyone presenting a valid certificate can pass this check.

In the [28 December 2026 test](https://github.com/platform-factory/platform-factory/blob/main/docs/build-log/sign-in-page.md), signed-out visitors reached the sign-in page. The gateway rejected direct connections without a trusted certificate. The team did not test a signed-in visitor from outside the account. The [additional address check](https://github.com/platform-factory/platform-factory/blob/main/docs/design/workload-delivery.md#public-addresses) only logs mismatches.

Keep the sign-in page on until we decide to open a service. The certificate check stays on. [ADR-0029](https://github.com/platform-factory/platform-factory/blob/main/docs/adr/0029-cloudflare-in-front-of-production.md) explains the design.

## Give a service a public address

Add one file, `external/<domain>/<name>.yaml`. The folder is the approved domain that owns the service. This is Hello World's, [`external/orders/hello-world.yaml`](external/orders/hello-world.yaml):

```yaml
host: hello-world
service: hello-world
port: 80
```

After the merge, Argo CD in the production cluster publishes it at `https://<host>.juniperbaylabs.com`. Juniper Bay Labs is a made-up company. Every address uses HTTPS and the web firewall, and a route file cannot turn either off. The service must answer `GET /healthz`. Remove the file to take the address down.

`port` is the Service's port. An optional `path` limits the route to one path prefix. A folder that is not an [approved domain](https://github.com/platform-factory/platform-domains/tree/main/domains) fails the pull request check, and the cluster ignores it.

The [route chart](https://github.com/platform-factory/platform-config/tree/main/fleet/route) turns the file into Kubernetes resources. [platform-network](https://github.com/platform-factory/platform-network/blob/main/prod/edge.yaml) lists the address, certificate and firewall, and [platform-management](https://github.com/platform-factory/platform-management#public-web-addresses) applies them. The Cloudflare settings are made by hand and are not in Git.

**Approval is off for now.** Changes under `external/` and `.github/` normally need the `security` team's approval. It was switched off on 26 December 2026 because that team has one member, who cannot approve their own pull request. Until it is back on, anyone who can merge here can put a production service behind the sign-in page without a second person's approval. Switch it on when a second person joins, using the [last recorded rule](https://github.com/platform-factory/.github/blob/main/rulesets/edge-config/20261111T215153Z-10-after-workflow-reviewers.json).

## What the check refuses

The `main-protection` ruleset requires the `route files` check to pass on every pull request. It also blocks force pushes and the deletion of `main`. The check refuses:

- a YAML file anywhere but `external/<domain>/<name>.yaml` or `internal/<domain>/<name>.yaml` (outside `.github/`, `scripts/` and `tests/`), or one ending in `.yml`
- a folder that is not an approved domain
- a file that is not exactly one YAML mapping
- a missing `host`, `service` or `port`, or any key other than those and `path`
- a file name or `host` that is not 2 to 32 lowercase letters, digits and hyphens, starting with a letter and not ending with a hyphen
- a `service` that is not a valid Kubernetes name, a `port` that is not a whole number from 1 to 65535, or a `path` that does not start with `/`
- a `host` used twice anywhere in this repository
- two public routes in one domain that name the same Service

Nothing publishes the `internal/` folder today. It is reserved for private routes.

The route chart checks each field again when Argo CD renders the file, and is a little stricter. For example, it allows a name of at most 51 characters. For a service with several workloads, name one of them, such as `checkout--api`. The last two rules compare files, so only this check makes them.

To run it yourself, clone `platform-domains` beside this repository. You need Python 3 and PyYAML.

```sh
python3 scripts/check_routes.py --self-test
python3 scripts/check_routes.py --domains ../platform-domains
```

The first command runs the [test cases](tests/check-fixtures). Every bad route must be refused by the rule it names, and every good one must pass.

## Development tests

The [development preview](fleet/) renders a proposed internal route. The [private test](fleet/private/) used standalone Envoy with synthetic credentials. It forwarded an authenticated `GET /` to the private Hello World service in Orders without public DNS or a load balancer. The [operator removed the proxy](https://github.com/platform-factory/platform-factory/blob/main/docs/build-log/development-pilot.md#private-traffic) and test certificate afterwards. The [kgateway trial](fleet/private/kind.md) used a disposable local cluster and a synthetic backend. The [development test](fleet/private/README.md#why-the-controller-stays-offline) kept that controller off shared GKE.

[Which controls apply to a workload?](https://github.com/platform-factory/platform-factory/blob/main/docs/security.md)

[Platform Factory](https://github.com/platform-factory/platform-factory) · [Apache 2.0](LICENSE) · [Attribution](NOTICE) · [Citation](CITATION.cff)
