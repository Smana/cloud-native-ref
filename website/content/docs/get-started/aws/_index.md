---
title: AWS
weight: 20
description: Deploy the platform on AWS — three sequential stages, about thirty minutes.
lastVerified: 2026-12-18
---

AWS is one of two implemented cloud lanes — see
[GCP]({{< relref "/docs/get-started/gcp/_index.md" >}}) for the other, and
[Cloud support]({{< relref "/docs/platform/foundations/cloud-support.md" >}}) for
what each one runs. Every stage below is an OpenTofu stack orchestrated by
[Terramate](https://terramate.io/); each stack declares the ones it depends on
(`after` in its `stack.tm.hcl`), so Terramate always applies them in the right
order even when you run one command that spans several stages.

{{< callout type="warning" >}}
**`aws-0` is torn down, and the committed configuration is GCP-primary.**
`primary_cloud = "gcp"` in `opentofu/config.tm.hcl`, so `gcp-0` hosts ZITADEL
and `clusters/aws-0/security/zitadel.yaml` is suspended; ADR-0027 does not
support an AWS cluster beside a GCP primary. Rebuilding `aws-0` means moving the
identity provider back first —
[Migrate the identity provider]({{< relref "/docs/guides/migrate-the-identity-provider.md" >}}).
[Maku](https://maku.build)'s factory is fenced to `gcp-0` (`factory: gcp-0` in
`.github/agent-factory.yaml`), so a rebuilt `aws-0` takes no agent work until
that fence moves too.
{{< /callout >}}

## Configure before deploying

**Every stack already has a `variables.tfvars` committed**, holding values that
deploy against the reference environment. You are editing a working
configuration, not authoring one — which also means the fastest way to see what
a stack expects is to read the file already sitting next to it.

1. Edit `opentofu/config.tm.hcl` — region, EKS cluster name, the Helm chart
   versions used by the bootstrap (`cilium_version`, `flux_operator_version`,
   `flux_instance_version`), and `openbao_url`.
2. Edit the `variables.tfvars` in each stack directory
   (`opentofu/aws/network/`, `opentofu/aws/openbao/cluster/`,
   `opentofu/aws/openbao/management/`, `opentofu/aws/eks/init/`,
   `opentofu/aws/eks/configure/`), replacing the reference values with yours —
   principally `cluster_name`, `env`, `private_domain_name` and
   `public_domain_name` — and above all `flux_sync_url` in
   `opentofu/aws/eks/configure/variables.tfvars`: the URL of *your* fork,
   which is what Flux actually syncs from.
3. Edit `opentofu/shared/tailscale/variables.tfvars` — `tailnet` and
   `admin_users` are the reference tailnet's identity, and this stack is the
   first thing the root deploy applies; point them at your own tailnet.
4. Export the one secret Terraform needs from the environment rather than a
   file:

   ```bash
   export TF_VAR_tailscale_api_key=<YOUR_TAILSCALE_API_KEY>
   ```

5. Decide on Vertex AI federation. `aws-0`'s model gateway reaches Gemini on
   Vertex AI through Workload Identity Federation, with no Google key
   ([ADR-0063]({{< relref "/docs/decisions/0063-aws-to-gcp-workload-identity-federation.md" >}})).
   The committed `opentofu/shared/aws-gcp-federation/variables.tfvars` sets
   `vertex_federation_enabled = true`, and that stack runs on **every** deploy,
   so an AWS deploy then needs Google Application Default Credentials and the
   `xplane_vertex_predict` role that `opentofu/gcp/gke/init` creates. On an
   AWS-only fork, turn it off and clear the two values the cluster receives:

   | File | Set |
   |---|---|
   | `opentofu/shared/aws-gcp-federation/variables.tfvars` | `vertex_federation_enabled = false` |
   | `opentofu/aws/eks/configure/variables.tfvars` | `gcp_project_id = ""` and `gcp_vertex_wif_audience = ""` |

   With the flag off the stack never calls Google, and empty values leave the
   gateway with no Google identity.

6. Decide on the AI layer. **`ai-gateway` and `agent-platform` are unsuspended
   in Git** (`clusters/aws-0/`), and both read model-provider keys that a fork does
   not have: `platform-llm-api-keys` in AWS Secrets Manager, plus keys in
   OpenBao. Nothing fails at deploy time; the gateway serves errors and the
   agent runs fail later. Either seed the keys
   ([gateways](https://airef.ogenki.io/docs/how-it-works/gateways/)) or
   set `spec.suspend: true` in `clusters/aws-0/ai-gateway.yaml` and
   `clusters/aws-0/agent-platform.yaml`. Set it in Git: a `flux suspend` is
   undone by the next sync. GPU serving is already off.

### Expiring old generation archives is not a manual step

Each CNPG cluster generation writes to its own `xplane-*` prefix and nothing
reclaims them by hand — the bucket's own claim carries a
`BucketLifecycleConfiguration` that expires them automatically, scoped so it
cannot touch the dated seeds (named `zitadel-*` / `harbor-*`, never
`xplane-`). See `infrastructure/aws-0/cloudnative-pg/s3-bucket.yaml`.

## Deploy

```bash
cd opentofu
terramate script run deploy          # TM_CLOUD defaults to aws
```

**That is the whole deploy.** One command, from `opentofu/`, for all three
stages — that is what Terramate is for. It resolves the dependency graph and
applies every stack in order; there is no stage you have to drive by hand. The
one exception is the very first deploy on a new platform:

{{< callout type="warning" >}}
**The first deploy on a new platform ends red at `stage5-verify-openbao-oidc`,
and that is expected.** OpenBao's management stack runs before ZITADEL has
issued OpenBao's OIDC client, so it cannot create the `oidc/` mount yet. Create
it once, then resume — from the repository root:

```bash
terramate -C opentofu/aws/openbao/management script run deploy
cd opentofu && terramate script run deploy
```

On a `TM_CLOUD=aws,gcp` run, `TM_CLOUD=gcp terramate -C opentofu/gcp/gke/init script run deploy`
resumes just the GCP stacks the halt skipped. See
[OIDC client rotation]({{< relref "/docs/platform/security/openbao.md#oidc-client-rotation" >}}).
{{< /callout >}}

No cloud flag either: `TM_CLOUD` defaults to `aws`, so this builds the AWS lane
and skips GCP. Set `TM_CLOUD=aws,gcp` (or `all`) to build both clouds in the same
run — see [Commands]({{< relref "/docs/reference/commands.md" >}}).

What that one command does, in order:

**`shared/tailscale`** first — the tailnet-wide singletons `network` declares in
its `after` list. The same run also applies `shared/aws-gcp-federation`, which
belongs to the `shared` lane rather than either cloud: it lets `gcp-0` reach the
public Route 53 zone and, with `vertex_federation_enabled`, lets `aws-0`'s model
gateway call Vertex AI. It costs nothing idle.

**Stage 1 — the network.** A VPC across three availability zones, public and
private subnets, a Route53 private hosted zone, VPC endpoints, and the Tailscale
subnet router EC2 instance that gives you private access to everything built
after this point.

**Stage 2 — OpenBao.** The lineage (a persistent seal key and the snapshot
bucket), then the cluster behind a Network Load Balancer, then its
configuration. As committed, `opentofu/aws/openbao/cluster/variables.tfvars` sets
`mode = "dev"`: a single `t3.micro` on single-node Raft, enough to follow these
guides and not highly available. Set `mode = "ha"` for the five-node Raft cluster
on spot instances — the same configuration steps apply either way.

Either way the cluster is auto-unsealed via AWS KMS with the lineage's key, and
`./scripts/provision/openbao-config.sh rehydrate` brings its contents back from the newest
snapshot — so there is no manual `bao operator init` / `unseal` step, and on the
first deploy of a lineage the root token and recovery keys are written to two
separate AWS Secrets Manager entries. The management stack then layers a
three-tier PKI (root → intermediate → leaf) and the policies each cluster's JWT
auth roles bind. Taking the AWS root offline is decided but not yet performed —
see the callout on
[PKI & Secrets]({{< relref "/docs/platform/security/pki-and-secrets.md" >}}) and
[ADR-0033]({{< relref "/docs/decisions/0033-openbao-store-of-record-lineage.md" >}}).

**Stage 3 — Kubernetes.** `aws/eks/init` runs a two-stage bootstrap internally:
the EKS cluster comes up with the temporary VPC-CNI bootstrap addon, then that is
replaced with Cilium (which also replaces kube-proxy) and the Flux Operator and
Instance are installed — the point at which the cluster starts reconciling the
rest of this repository from Git. A third internal step recycles any node-group
node whose ENIs predate Cilium so it can pick up prefix delegation (see
`opentofu/aws/eks/init/workflows.tm.hcl`).

{{< callout type="info" >}}
`aws/eks/configure` is applied twice — once by `eks/init`'s stage 2, which shells
into it, and once as its own stack when Terramate reaches it. The second apply is
a no-op, so this is waste rather than breakage, but it is why the run reports one
more stack than you might expect. GKE does the same thing.
{{< /callout >}}

### Deploying one stack on its own

Rarely needed, and never required by the flow above — but each stack's script
also runs from its own directory, which is useful when re-running a single stage
after a failure:

```bash
cd opentofu/aws/eks/init
terramate script run deploy          # just the Kubernetes stage
```

## Verify

The API endpoint is private, so the Tailscale subnet router from stage 1 must be
up first (`tailscale status`):

```bash
aws eks update-kubeconfig --region eu-west-3 --name aws-0
kubectl get nodes
flux get kustomizations
```

Once the deploy finishes, Flux takes over and reconciles the rest without any
further command from you: Security (External Secrets, cert-manager, Kyverno),
Infrastructure (Cilium policies, Gateway API, Karpenter), Observability
(VictoriaMetrics, VictoriaLogs, Grafana) and Tooling (Harbor, Headlamp,
Homepage).

**That is where a bootstrap actually succeeds or quietly stalls**, so there is a
page for checking it layer by layer:
[Verify the cluster]({{< relref "/docs/get-started/aws/verify.md" >}}).

ZITADEL comes up with **nothing configured in it**, so Google login does not work
until you run the setup steps in
[Set up single sign-on]({{< relref "/docs/get-started/sso.md" >}}) — the same
steps on both clouds, with different values.

See also [Access]({{< relref "/docs/get-started/access.md" >}}) for reaching the
VPN, OpenBao, the cluster and the dashboards, and
[Teardown]({{< relref "/docs/get-started/aws/teardown.md" >}}) when you are
done.
