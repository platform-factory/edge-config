# edge-config

This repository decides which services have a public web address. Only production can be public. Development and staging have no public entry point.

**Do not add a file under `external/` yet.** Nothing is published right now. Hello World came back for a few minutes on 28 December 2026 (UTC) and was taken down again: the web firewall mistakes Cloudflare's sign-in cookie for an attack, so people who sign in get `403 Forbidden`. The firewall rule must be fixed first.

Two protections stand in front of every address, and a route file cannot turn either off:

1. Cloudflare asks every visitor to sign in. The rule admits only members of this project's Cloudflare account.
2. The gateway accepts only connections that carry Cloudflare's client certificate, so nobody can go around the sign-in page.

Both were tested on 28 December 2026 (UTC), with nothing published and with Hello World behind them. Keep them on: Hello World has not had a security test. [ADR-0029](https://github.com/platform-factory/platform-factory/blob/main/docs/adr/0029-cloudflare-in-front-of-production.md) explains the design.

## Give a service a public address

Add one file, `external/<domain>/<name>.yaml`. The folder is the approved domain that owns the service. This is the file Hello World used, `external/orders/hello-world.yaml`:

```yaml
host: hello-world
service: hello-world
port: 80
```

After the merge, Argo CD in the production cluster publishes it at `https://<host>.juniperbaylabs.com`. Juniper Bay Labs is a made-up company. Every address uses HTTPS and the web firewall, and a route file cannot turn either off. The service must answer `GET /healthz`. Remove the file to take the address down.

`port` is the Service's port. An optional `path` limits the route to one path prefix. A folder that is not an [approved domain](https://github.com/platform-factory/platform-domains/tree/main/domains) fails the pull request check, and the cluster ignores it.

The [route chart](https://github.com/platform-factory/platform-config/tree/main/fleet/route) turns the file into Kubernetes resources. [platform-management](https://github.com/platform-factory/platform-management#public-web-addresses) creates the address, certificate and firewall. The Cloudflare settings are made by hand and are not in Git.

**Approval is off for now.** Changes under `external/` and `.github/` normally need the `security` team's approval. It was switched off on 26 December 2026 because that team has one member, who cannot approve their own pull request. Until it is back on, anyone who can merge here can put a production service behind the sign-in page without a second person's approval. Switch it on when a second person joins, using the [last recorded rule](https://github.com/platform-factory/.github/blob/main/rulesets/edge-config/20261111T215153Z-10-after-workflow-reviewers.json).

## Earlier tests

The [development preview](fleet/) renders a proposed internal route. The [private test](fleet/private/) used standalone Envoy with synthetic credentials. It forwarded an authenticated `GET /` to the private Hello World service in Orders without public DNS or a load balancer. The [operator removed the proxy](https://github.com/platform-factory/platform-factory/blob/main/docs/build-log/development-pilot.md#private-traffic) and test certificate afterwards. The [kgateway trial](fleet/private/kind.md) used a disposable local cluster and a synthetic backend. The [development test](fleet/private/README.md#why-the-controller-stays-offline) kept that controller off shared GKE.

[Which controls apply to a workload?](https://github.com/platform-factory/platform-factory/blob/main/docs/security.md)

<details>
<summary>Historical reference · route configuration</summary>

## Earlier single-cluster routes

Each route lives in one file. Its folder selects the gateway. Routes under `internal/` use the internal gateway. Routes under `external/` use the public gateway and required security approval.

For example, [hello-internal.yaml](external/svc-hello/hello-internal.yaml) defines an external route despite its name. The [pull request that moved it](https://github.com/platform-factory/edge-config/pull/7) merged without approval while the owner temporarily lifted the rule. The [ruleset history](https://github.com/platform-factory/.github/blob/main/rulesets/README.md) records the change.

[platform-bootstrap](https://github.com/platform-factory/platform-bootstrap/tree/main/layers/1-network) defines the DNS zones and Cloud Armor policy. The [route chart](https://github.com/platform-factory/platform-config/tree/main/charts/route) maps each file to Kubernetes resources.

## The rule

The `main-protection` ruleset requires a passing `route files` check on every pull request. Changes under `external/` or `.github/` also needed one approval from the `security` team until 26 December 2026. The ruleset blocks force pushes and deletion of `main`.

`.github/` is on the list because a pull request that edits the workflow can
make its own required check pass (edge-config#19, in M3). That pattern was
added on 2026-11-11. `.github/CODEOWNERS` names `security` for `/external/`
and `platform` for everything else, but the ruleset does not turn on
code-owner review, so CODEOWNERS is not what blocks a merge.

## The route tree

A route is one file, `<exposure>/<system>/<route>.yaml`, with `<exposure>` either
`external` or `internal`, and `<system>` a System with a tenant file in
[`systems`](https://github.com/platform-factory/systems) `tenants/`. Today the
tree held one route:

```
external/
└── svc-hello/
    └── hello-internal.yaml   host: hello-internal, service: svc-hello, port: 80
```

`internal/` holds no route. `hello-internal.yaml` began in `internal/` and was
moved into `external/` by one `git mv` in edge-config#7, merged on 2026-11-03.
That was the flip case of claim C-09 ("the flip forces review"). The file's
name and the comments inside it date from before the move. The folder is what
makes it external, so its hostname is `hello-internal.ref.thecloudgeek.io`.

The file has four fields: `host`, a label (`^[a-z][a-z0-9-]{0,30}[a-z0-9]$`),
`service`, a Service in the System's namespace, `port`, an integer from 1 to
65535, and optionally `path`, a prefix (default `/`). There is **no `exposure`
field**: the folder is the only thing that says how exposed a route is, and the
platform reads it
([ADR-0021 §2](https://github.com/platform-factory/platform-factory/blob/main/docs/adr/0021-the-approval-boundary-on-the-config-connector-engine.md)).
The hostname is `<host>.ref.thecloudgeek.io` for an external route and
`<host>.internal.ref.thecloudgeek.io` for an internal one. A route changes no
DNS: each zone has one wildcard record.

Moving a route from internal to external is one `git mv` of its file into
`external/<system>/`, which changes nothing in it. That pull request touches
`external/`, so it needs an approval from `security`. Removing a file removes
its route.

## What the cluster does with a file

[`apps/edge-routes.yaml`](https://github.com/platform-factory/platform-config/blob/main/apps/edge-routes.yaml)
in `platform-config` holds two ApplicationSets, `edge-external` and
`edge-internal`. Each reads one folder of this repo's `main` and makes one Argo
CD Application per file, named `edge-<exposure>-<system>-<route>`. The
Applications run in the Argo CD project `edge`, which may write an HTTPRoute
and a GCPBackendPolicy and nothing else. Each one renders
[`charts/route`](https://github.com/platform-factory/platform-config/tree/main/charts/route)
into the System's namespace, with the route file and the environment's facts
as its values. The
ApplicationSet adds `platform.exposure` (from the folder), `platform.system`
and `platform.route` (from the path) above every value file, so a route file
cannot set them.

The chart renders an HTTPRoute on the platform's Gateway for that exposure
(`external` or `internal`, in namespace `edge`), with the hostname
`<host>.<zone>`. For an external route it also renders a GCPBackendPolicy,
named after the Service, that attaches the Cloud Armor policy `edge-external`.
Its closed schema refuses an unknown key at every level, including a top-level
`exposure`, `system` or `route`. It also refuses to render into a namespace
other than the System's, or into `edge`. When a file is removed, the
ApplicationSet deletes its Application, and the Application's finalizer
removes its HTTPRoute and GCPBackendPolicy.

The cluster is torn down between sessions on purpose, so nothing here is
served while it is down.

## The pull-request check

`scripts/check_routes.py` runs on every pull request and every push to `main`,
as the job `route files` in `.github/workflows/check.yml`. It has been a
required check since 2026-10-29. The comment at the top of that workflow
still says the check is advisory ("What is not enforced" says why it
stays). It first runs
`--self-test`: every must-fail fixture in `tests/check-fixtures/` must be
refused by the rule its `expect` file names, and every must-pass fixture must
pass. Then it checks the real files and refuses:

- a YAML file anywhere but `<exposure>/<system>/<name>.yaml` (outside
  `.github/`, `scripts/` and `tests/`), or one ending in `.yml`;
- a file that is not exactly one YAML mapping;
- a top-level `exposure`, `system` or `route` key, or any other unknown key;
- a missing `host`, `service` or `port`;
- a file name or a host outside the host grammar;
- a `service` that is not a DNS label, a port that is not an integer from 1 to
  65535, or a `path` that does not start with `/`;
- a folder that names neither an approved domain nor an earlier System;
- a host used twice anywhere in the repo, in either folder;
- two external routes in one System naming the same Service (GKE attaches one
  GCPBackendPolicy to a Service).

`charts/route`'s schema makes the field rules again when the platform renders
the file. The last three rules compare files or read the `systems` repo, so
only this check makes them.

To run it offline, from a folder that holds clones of `systems`,
`platform-domains` and `edge-config`, and with the `pf-try` image built in step 1 of the project’s
[offline checks page](https://github.com/platform-factory/platform-factory/blob/main/docs/TRY-IT.md)
(this is its step 6):

```sh
tar -cf - systems platform-domains edge-config | docker run --rm -i pf-try sh -euc '
  tar -xf - && cd edge-config
  python3 scripts/check_routes.py --self-test
  python3 scripts/check_routes.py --systems ../systems --domains ../platform-domains'
```

On 2026-11-28 it ran 42 fixtures (36 must-fail, each refused by the rule it
names, and 6 must-pass), then printed `ok   every route file passes`. Without
Docker, run the same two `python3` lines from a clone of this repo that has a
clone of `systems` and `platform-domains` beside it, with Python 3 and PyYAML installed. This runs the
pull-request check only. The cluster's refusals, below,
need the cluster.

## What is enforced where

- **The approval** for `external/` and `.github/`: GitHub, by the ruleset
  above. Nothing in the cluster checks that a merged route was approved.
- **A route file's shape**: this check, on the pull request, and
  `charts/route`'s schema, when Argo CD renders the file.
- **A route a team makes itself**, outside this repo: the cluster refuses it,
  by three gates.
  - RBAC. A team's identity holds Kubernetes' `admin` role in its namespace,
    which does not include the Gateway API or GKE kinds, so it cannot create an
    HTTPRoute or a GCPBackendPolicy.
  - The tenant's Argo CD project (`charts/system` in `platform-config`). It
    refuses an Ingress and any Gateway API or GKE networking kind from the
    service's own repo.
  - Kyverno, at admission. `deny-edge-objects` refuses an Ingress, the Gateway
    API kinds and the GKE gateway policy kinds in a tenant namespace, except
    from the identities the platform's own routes need (the policy file lists
    them). It refuses a Service of type `LoadBalancer` or `NodePort` from
    anyone. `require-system-label` refuses a route kind that does not carry
    its namespace's System label.

  In M3 (claim C-11), 33 attempts on three doors (a team's identity, the
  operator's own `kubectl`, and a service's repo through Argo CD) were all
  refused. RBAC and the Argo CD project refused several of them before the
  Kyverno policy ran; the build log has the table of who refused what.

## What is not enforced

- **Separated duties.** One person holds every role: the same person writes
  every pull request and is the only member of `security`. M3 showed that
  GitHub enforces a path-scoped rule, not that a second person reads the
  change. The owner can also lift the rule: the flip in edge-config#7 merged
  on 2026-11-03 after the owner lifted it for ten seconds, and the build log
  lists that merge as slipped.
  One consequence: a pull request that person writes under `external/**` or
  `.github/**` cannot merge unless the owner lifts the rule, because GitHub
  does not let an author approve their own pull request. So two comments
  there stay out of date, the top of `.github/workflows/check.yml` and the
  comment in `external/svc-hello/hello-internal.yaml`: the rule is not lifted
  for a comment.
- **The meaning of a folder.** The mapping from a route's folder to its
  exposure (`apps/edge-routes.yaml`), the route chart and the Kyverno policies
  all live in `platform-config`, whose ruleset requires no approval and no
  passing check. A change there can change what `external/` means with no
  security review.

## What broke

The M3 build log,
[`docs/build-log/m3-approval-boundary.md`](https://github.com/platform-factory/platform-factory/blob/main/docs/build-log/m3-approval-boundary.md),
records every case run against this repo and what broke. The finding that
changed this repo's rule is edge-config#19: a pull request that edited the
check's own workflow passed the required check with a route the check refuses.
It was not merged, and since 2026-11-11 a change under `.github/` needs
`security`'s approval.

## About Platform Factory

[Platform Factory](https://github.com/platform-factory/platform-factory) · [How it was built](https://github.com/platform-factory/platform-factory/blob/main/docs/archive/README.md#how-this-was-built) · [Apache 2.0](LICENSE) · [Attribution](NOTICE) · [Citation](CITATION.cff)

## Status

**Status, 2026-11-28:** built in M3 (*Approval boundary*), which closed on
2026-11-03. The `.github/` pattern was added after the close, on 2026-11-11.
The route tree and the check have not changed since the flip merged on
2026-11-03. This page was rewritten on 2026-11-28; the earlier text, written
while M3a was in progress, is in git history.

</details>
