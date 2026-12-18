---
title: Set up single sign-on
weight: 30
description: The ordered commands that give a fresh cluster working Google login, on either cloud, and the one step no script can do for you.
lastVerified: 2026-12-18
---

These are the steps that turn a running ZITADEL into a working Google login for
Grafana, Harbor, the Flux UI and Headlamp — the same steps on both clouds, with
different values. **The deploy already runs steps 1–3** on the cluster that
hosts the directory (the last job of `opentofu/aws/eks/init` and
`opentofu/gcp/gke/init`), so on a healthy build you only grant yourself admin
(step 4) and check the Google redirect URI. Re-run 1–3 by hand when the deploy
printed `[warn] … re-run it by hand`, or after a restore.

For what the resulting stack actually does — and why ZITADEL sits in the middle
of it — see
[Authentication]({{< relref "/docs/platform/security/authentication.md" >}}).

## The values for your cluster

Everything below is the same on both clouds except these. `gcp-0` hosts the
directory today (`primary_cloud = "gcp"`); the other columns are the forms for a
rebuilt `aws-0` and for a cluster that consumes another cloud's directory.

| | `gcp-0` hosting (today) | `aws-0` hosting | `gcp-0` consuming `aws-0`'s |
|---|---|---|---|
| `--cluster` / `--cloud` | `gcp-0` / `gcp` | `aws-0` / `aws` | `gcp-0` / `gcp`, plus `--idp-cloud aws` |
| account flag | `--project ogenki-435905` | `--region eu-west-3` | both |
| `IDP_URL` | `https://auth.gcp.cloud.ogenki.io` | `https://auth.cloud.ogenki.io` | `https://auth.cloud.ogenki.io` |
| `PRIVATE_DOMAIN` | `priv.gcp.ogenki.io` | `priv.aws.ogenki.io` | `priv.gcp.ogenki.io` |
| step 2 | **required** | **not needed** — External Secrets uses EKS Pod Identity, granted by OpenTofu | **required** |
| `OPENBAO` | the `--openbao-*` flags plus `--mirror-openbao` | the `--openbao-*` flags: step 1 re-points OpenBao's OIDC client too | empty — the hosting cluster's run rotates OpenBao OIDC, and step 3 is not run |

Set them once and the rest of the page copies straight into a shell:

{{< tabs >}}
{{< tab name="gcp-0 hosting (today)" >}}

```bash
CL="--cluster gcp-0 --cloud gcp --project ogenki-435905"
# gcp-0's ExternalSecrets read OpenBao, so step 1 also mirrors each client there.
OPENBAO="--openbao-url https://bao.priv.gcp.ogenki.io:8200 --openbao-root-token-secret openbao-priv-gcp-root-token --openbao-ca-file opentofu/gcp/gke/configure/.tls/ca.pem --mirror-openbao"
export IDP_URL=https://auth.gcp.cloud.ogenki.io
export PRIVATE_DOMAIN=priv.gcp.ogenki.io
```

{{< /tab >}}
{{< tab name="aws-0 hosting" >}}

```bash
CL="--cluster aws-0 --cloud aws --region eu-west-3"
OPENBAO="--openbao-url https://bao.priv.aws.ogenki.io:8200 --openbao-root-token-secret openbao/cloud-native-ref/tokens/root --openbao-ca-file opentofu/aws/openbao/management/.tls/ca.pem"
export IDP_URL=https://auth.cloud.ogenki.io
export PRIVATE_DOMAIN=priv.aws.ogenki.io
```

{{< /tab >}}
{{< tab name="gcp-0 consuming aws-0's" >}}

```bash
CL="--cluster gcp-0 --cloud gcp --project ogenki-435905 --idp-cloud aws --region eu-west-3"
OPENBAO=""
export IDP_URL=https://auth.cloud.ogenki.io
export PRIVATE_DOMAIN=priv.gcp.ogenki.io
```

{{< /tab >}}
{{< /tabs >}}

## The steps

The order is load-bearing: each one creates what the next reads. Running only the
first leaves you with OIDC clients and no way to log in through Google.

Every step is idempotent — re-running prints `[skip …]` and changes nothing.

```bash
# 1. Register the OIDC clients, the project, its roles, and
#    projectRoleAssertion. That last one is not optional: with it off ZITADEL
#    puts NO roles in any token AND leaves ctx.v1.user.grants empty inside the
#    groups action, so every consumer authenticates and then has no groups.
#    On a hosting cluster, $OPENBAO points OpenBao at whatever client ZITADEL
#    now holds; leaving it out strands OpenBao on a client ZITADEL forgot.
#    A client id that REPLACES one the cluster held also restarts the
#    Deployments reading it from env (oauth2-proxy, Headlamp, Grafana), once
#    their Secret carries it. Only with kubectl on --cluster; otherwise it warns.
./scripts/provision/zitadel-oidc-clients.sh sync $CL $OPENBAO --apply
```

```bash
# 2. GCP ONLY. Let External Secrets read what step 1 just created. Those secrets
#    did not exist when the OpenTofu stack applied, so nothing granted access to
#    them. On AWS this step does not exist — External Secrets authenticates with
#    EKS Pod Identity, which OpenTofu already granted.
./scripts/provision/secret-store.sh grant --cloud gcp --project ogenki-435905 --apply
```

```bash
# 3. The Google identity provider, the LOGIN POLICY entry that actually enables
#    it, and the action that flattens project roles into a `groups` claim.
#    Creating the provider without the policy entry gives "User not found".
#    The link-only GitHub IdP exists only when `zitadel-github-idp` (the GitHub
#    OAuth App's client id and secret) is in this cloud's store; without it
#    the sync skips it.
IDP_URL=$IDP_URL ./scripts/provision/zitadel-idp.sh sync $CL --apply
```

### What step 1 registers

`zitadel-oidc-clients.sh` keeps one table of consumers and converges ZITADEL to
it. Each client lands in the cluster's secret store under its own key, where an
`ExternalSecret` picks it up. The client **type** decides what ZITADEL creates:

| Type | ZITADEL app | Secret | Access token | Used by |
|---|---|---|---|---|
| (default) | Web, client secret | yes | opaque bearer | Grafana, Headlamp, the Headlamp auth proxy, the Flux UI, Harbor, OpenBao |
| `jwt` | Web, client secret | yes | JWT | the Maku rooms proxy, so the broker and the factory verify tokens offline |
| `native` | Native, no auth method | none | JWT | the `maku` CLI's device flow (client `roomctl`, the CLI's former name) — no secret exists to leak |
| `native-pkce` | Native, no auth method | none | JWT | a laptop MCP client on authorization code + PKCE, redirected to loopback `:8976` |

A public client (`native`, `native-pkce`) has no secret by design; the script
still stores its client id, because the services that verify its tokens need to
know it. Step 1 also creates the machine users Maku's integrations authenticate
as (client credentials, no project role, so their tokens carry no `groups`).

**There is no manual step for Harbor.** Step 1 already wrote its client id and
secret to the `harbor-oidc` store entry; an `ExternalSecret` syncs that into the
cluster and Harbor's `HelmRelease` renders it into `CONFIG_OVERWRITE_JSON`
declaratively — the same shape as every other consumer. It converges on its own
within the `ExternalSecret` refresh interval and the next `HelmRelease`
reconcile. See [ADR-0028]({{< relref "/docs/decisions/0028-harbor-oidc-config-overwrite-json.md" >}}).

**Then log in once through Google**, at any consumer. That first login is what
CREATES your ZITADEL user — the IdP auto-registers it — so there is nobody to
authorise before it. Afterwards:

```bash
# 4. Give yourself the admin role. Group-based RBAC (cluster-admin via the
#    `admin` group) does nothing until a user actually holds it.
./scripts/provision/zitadel-oidc-clients.sh sync $CL --grant-admin you@example.com --apply
```

## The one step no script can do

The OAuth client's **authorized redirect URI**, on the Google side, must list:

```
https://auth.<public domain>/ui/login/login/externalidp/callback
```

Google accepts many redirect URIs on one client, so a single client serves every
cluster — add both clusters' URIs once and you are done.
`zitadel-idp.sh` prints the exact URI on every run and cannot add it for you.

## Then check it worked

Open Grafana, Harbor, the Flux UI or Headlamp. You should be offered a Google
button rather than a username field, and after logging in your ZITADEL user
exists.

The per-cloud verify pages cover the rest of the post-deploy checks:
[aws-0]({{< relref "/docs/get-started/aws/verify.md" >}}) ·
[gcp-0]({{< relref "/docs/get-started/gcp/verify.md" >}}).

{{< callout type="warning" >}}
**A restored ZITADEL can predate its own configuration.** The hosting cluster
bootstraps its database from a frozen backup (`gcp-0`: `zitadel-20261127-609288c0`), so a cluster rebuilt today comes back with
whatever OIDC clients and roles existed when that seed was taken — not the ones
this page creates. Re-run steps 1 and 3 after a restore; they are idempotent
and will fill in whatever the seed is missing. Harbor needs no re-run — it
converges from whatever step 1 last wrote to the `harbor-oidc` store entry. See
[Restore a database]({{< relref "/docs/guides/restore-a-database.md" >}}).
{{< /callout >}}

{{< callout type="info" >}}
**The admin PAT every script above needs is automatic, not a prerequisite.** The
chart writes it once, into the `iam-admin-pat` Secret in the `security`
namespace, at `FirstInstance`. On the cloud that hosts the directory, every run
reads that Secret first, and it wins: it overwrites the cloud store's copy when
they differ, because a fresh `FirstInstance` minted a new token. The store is
read only when the Secret is gone, after a restore. A cluster consuming another
cloud's directory reads that cloud's store and never writes it. Run hosting
syncs with `kubectl` pointed at the hosting cluster, since a leftover Secret
elsewhere would overwrite the stored token. Only a restore with nothing stored
needs a token minted by hand (below).
{{< /callout >}}

{{< callout type="warning" >}}
**A restore from a seed can leave no PAT anywhere.** `FirstInstance` does not
run on a restored database, so the chart writes no Secret, and the store has a
token only if this directory's first bootstrap captured one. When every script above fails
with `no ZITADEL admin PAT available`, mint a PAT for the `iam-admin` machine
user in the ZITADEL console, then:

```bash
kubectl create secret generic iam-admin-pat \
  -n security --from-literal=pat=<token>
```

The next deploy, or a re-run of step 1, persists it to the cloud store, so a
later rebuild of the same seed finds it there.
{{< /callout >}}

## Related

- [Authentication]({{< relref "/docs/platform/security/authentication.md" >}}) —
  what the stack does and where the two clouds genuinely differ
- [ADR-0024]({{< relref "/docs/decisions/0024-identity-provider-per-cloud.md" >}}) —
  why each cloud runs its own ZITADEL rather than sharing one
