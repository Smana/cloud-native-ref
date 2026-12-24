---
title: GCP
weight: 30
description: Deploy the platform on GKE — five prerequisites, three stages, two commands.
lastVerified: 2026-12-18
---

The GCP lane builds the same three-stage model as
[AWS]({{< relref "/docs/get-started/aws/_index.md" >}}) — network, then secrets
and PKI, then Kubernetes — on GKE Standard with self-managed Cilium.

**`gcp-0` is the live reference cluster.** GCP is the primary cloud
(`primary_cloud = "gcp"` in `opentofu/config.tm.hcl`), so `gcp-0` hosts ZITADEL,
runs the AI platform and is the cluster [Maku](https://maku.build)'s factory
works from (`factory: aws-0` in `.github/maku.yaml` currently owns this repository).

{{< callout type="info" >}}
**One knob picks the cloud: `TM_CLOUD`.** It defaults to `aws`, so
`terramate script run deploy` from `opentofu/` skips every GCP stack and exits 0
while doing so. Both clouds share one Terramate run order, and this is what keeps
an AWS deploy from building GCP as a side effect.

```bash
terramate script run deploy                    # aws alone (the default)
TM_CLOUD=gcp     terramate script run deploy   # gcp alone
TM_CLOUD=aws,gcp terramate script run deploy   # both
TM_CLOUD=all     terramate script run deploy   # every lane there is
```

It is a comma list, so a third cloud would need no new keyword. See
[Repository layout]({{< relref "/docs/reference/repository-layout.md" >}}) for
how a stack's lane is decided.
{{< /callout >}}

## Prerequisites

Read [Prerequisites]({{< relref "/docs/get-started/prerequisites.md" >}}) for the
tools (`mise install`) and GitHub App, then do the five below. The first three
are hand-created because each is chicken-and-egg or destructive to recreate; the
fourth is OpenTofu-managed but easy to skip and fails opaquely when you do; the
fifth is a quota check.

Substitute your own project IDs, organisation and billing account throughout.

### 1 · State bucket, in its own project

Nothing can `plan` until this exists — a stack that created it would have
nowhere to record that it had. It lives in a project that holds nothing else, so
deleting the workload project cannot take the state describing it
([ADR-0018]({{< relref "/docs/decisions/0018-per-cloud-opentofu-state.md" >}})).

```bash
gcloud projects create ogenki-tfstate --organization=<org-id>
gcloud billing projects link ogenki-tfstate --billing-account=<account-id>
gcloud services enable storage.googleapis.com --project=ogenki-tfstate
gcloud storage buckets create gs://ogenki-cloud-native-ref-tfstate \
  --project=ogenki-tfstate --location=europe-west4 \
  --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update gs://ogenki-cloud-native-ref-tfstate --versioning
```

Turn versioning on **before** the first apply. It is the only recovery path for a
truncated state file, and painful to add afterwards. If you pick a different
bucket name, edit it in every GCP `backend` block **and** in the two
`terraform_remote_state` readers that hardcode it —
`opentofu/gcp/gke/init/data.tf` and `opentofu/gcp/gke/configure/data.tf`.

### 2 · Cloud KMS key ring for OpenBao auto-unseal

Read as a data source, never managed, because **GCP cannot delete a key ring or a
crypto key**. A `tofu destroy` of a managed one reports success while destroying
only key *versions*, and the next build then fails with `ALREADY_EXISTS`.

```bash
gcloud services enable cloudkms.googleapis.com --project=<your-project>
gcloud kms keyrings create openbao-dev --location=europe-west4 --project=<your-project>
gcloud kms keys create openbao-unseal --location=europe-west4 \
  --keyring=openbao-dev --purpose=encryption --project=<your-project>
```

This survives teardown by design and costs nothing idle — it is not a leak.

### 3 · Tailscale OAuth client

Separate from the AWS cluster's client, so compromising one cluster's operator
does not force rotating the other's. Create it in the Tailscale admin console
(Settings → OAuth clients) with scopes `devices:core` and `auth_keys` (write),
tagged `tag:k8s-operator`, then publish it:

```bash
printf '{"client_id":"%s","client_secret":"%s"}' "$CLIENT_ID" "$CLIENT_SECRET" \
  | gcloud secrets create tailscale-k8s-operator-oauth \
      --project=<your-project> --replication-policy=automatic --data-file=-
```

The JSON keys are consumed verbatim into the chart's `operator-oauth` Secret —
do not rename them. This is the one prerequisite that is a live credential rather
than an empty container: **revoke it** if you decommission the project.

### 4 · The AWS↔GCP federation stack

{{< callout type="warning" >}}
Skip this and the deploy still succeeds — then certificates never issue, and
nothing on GCP tells you why. `Certificate` objects sit `False` indefinitely
while cert-manager and external-dns fail against AWS with `AccessDenied` or
`InvalidIdentityToken`, naming neither the missing stack nor the role.
{{< /callout >}}

`gcp-0` reaches the public Route 53 zone by assuming an AWS IAM role with a
projected ServiceAccount token — no access key
([ADR-0019]({{< relref "/docs/decisions/0019-cross-cloud-dns-federation.md" >}})).
That role and its OIDC provider live outside the GCP stack tree, in
`opentofu/shared/`, so they belong to the `shared` lane and run under **every**
value of `TM_CLOUD` — which cuts both ways: a plain AWS deploy applies this stack
(only its `destroy` is guarded), and so does the GCP deploy below, so normally
you only need to verify it applied. Apply it standalone only if you are deploying
a single stack directly:

```bash
cd opentofu/shared/aws-gcp-federation
tofu init
tofu apply -var-file=variables.tfvars
```

This stack has no Terramate ordering edge to the GCP stacks on purpose — an AWS
stack must not depend on a GCP one, nor the reverse. So on a fresh deploy `gcp-0`
can come up before it is applied, and you may see `AccessDenied` in both
controllers for the first few minutes. That is not a stuck deploy: once this
stack is applied, give Flux a couple of reconcile intervals.

It is also left applied across teardowns (its `destroy` is guarded behind
`TM_FEDERATION_DESTROY=true`). An IAM role and an OIDC provider cost nothing
idle, and a rebuilt `gcp-0` then gets public ingress immediately.

Note that the OIDC provider trusts an issuer URL built from the project,
location and cluster name. **Renaming or moving `gcp-0` breaks this stack** —
re-apply it after any such change.

### 5 · Regional `E2_CPUS` quota

Every node the platform builds is E2: the static `e2-standard-4` pool, the
`e2-standard-8` gVisor pool Maku's agent runs scale from zero, and the
Tailscale and OpenBao VMs. The regional `E2_CPUS` quota, not the generic `CPUS` one, binds:
when it runs out, a scale-up fails while the cluster autoscaler's own ceiling
(`autoscaling_max_cpu_cores`) still has room. Check it before the first deploy:

```bash
gcloud compute regions describe europe-west4 --project <your-project> \
  --flatten=quotas --filter='quotas.metric=E2_CPUS' \
  --format='value(quotas.usage,quotas.limit)'
```

## Configure

Every stack already ships a `variables.tfvars` in Git with values that deploy.
You are editing a working configuration, not writing one:

1. The root `opentofu/config.tm.hcl` — the Helm chart versions used by the
   bootstrap (`cilium_version`, `flux_operator_version`,
   `flux_instance_version`), shared with the AWS lane.
   (There is no GCP-specific config file to edit; the cloud gate lives in
   `scripts/provision/tm-provisioner.sh` and applies to both lanes.)
2. Each stack's `variables.tfvars` under `opentofu/gcp/` — the committed values
   point at the reference project (`europe-west4-a`, `COS_CONTAINERD`,
   2 × `e2-standard-4` spot). Project, region/zone and the private domain live
   in `opentofu/gcp/network/variables.tfvars`, the cluster name in
   `opentofu/gcp/gke/init/variables.tfvars`, and the URL of *your* fork
   (`flux_sync_url`) in `opentofu/gcp/gke/configure/variables.tfvars`. Change
   the project ID and domains to yours.
3. `opentofu/shared/tailscale/variables.tfvars` — `tailnet` and `admin_users`
   are the reference tailnet's identity, and this stack is the first thing the
   root deploy applies; point them at your own tailnet. It and `gcp/network`
   read the Tailscale API key from the environment:
   `export TF_VAR_tailscale_api_key=<YOUR_TAILSCALE_API_KEY>`.
4. Decide on the AI layer. **gcp-0 ships with `ai-gateway` and
   `agent-platform` unsuspended**, and both read model-provider keys a fork does
   not have. Gemini on Vertex AI needs no key: `gke/init` creates the
   prediction-only custom role `xplane_vertex_predict` (one permission,
   `aiplatform.endpoints.predict`), which a `GCPWorkloadIdentity` claim may
   grant the model gateway. GCP reserves a deleted custom role's id for 37 days,
   so a teardown drops the role from state instead of deleting it, and the next
   deploy adopts it (`task ops:gcp:adopt-custom-roles`). Nothing fails at deploy time; the
   gateway serves errors and agent runs fail later. Either seed the keys
   ([gateways](https://airef.ogenki.io/docs/how-it-works/gateways/)) or
   set `spec.suspend: true` in `clusters/gcp-0/ai-gateway.yaml` and
   `clusters/gcp-0/agent-platform.yaml`, in Git — a `flux suspend` is undone by
   the next sync. GPU serving is off.

   If you keep the factory, add `https://rooms.priv.gcp.ogenki.io/link/github/callback`
   to the Callback URLs of its GitHub App (`ogenki-agent-factory`) in the GitHub
   console, once per cluster that serves the account link. Without it the link fails
   with `The redirect_uri is not associated with this application`, and three failed
   attempts lock the user out for 10 minutes. After a successful link, the factory
   caches link lookups, misses included, for `api.access.ttl` (5 minutes).

## Deploy

One command. Terramate owns the dependency graph — that is what it is for — and
runs every stack in order.

```bash
cd opentofu
TM_CLOUD=gcp terramate script run deploy
```

`TM_CLOUD=gcp` selects both directions at once — it turns the GCP stacks on
*and* the AWS ones off, so there is no second flag to remember. That leaves
exactly what a GCP deploy needs:

```
shared/tailscale            shared/aws-gcp-federation
gcp/network                 gcp/openbao/cluster        gcp/openbao/management
gcp/gke/init                gcp/gke/configure
```

The two `shared/` stacks are in the list on purpose: they are owned by neither
cloud, so they run whatever `TM_CLOUD` says.

Confirm the selection before applying anything — `terramate list --tags=gcp`
prints the five GCP stacks, and a dry `TM_CLOUD=gcp terramate script run init`
prints a `[skip]` line for each AWS stack it passes over.

What that runs, in order:

- **`shared/tailscale`** first, because `gcp/network` names it in `after`. It
  owns the tailnet ACL both clouds share.
- **`gcp/network`** — the VPC with its node, pod, service and control-plane
  ranges, a **private Cloud DNS zone**, and the Tailscale subnet router that
  gives you access to everything built afterwards.
- **`gcp/openbao/{lineage,cluster,management}`** — the snapshot bucket and the
  node and drill identities, then OpenBao on Compute Engine behind an internal
  load balancer, auto-unsealed via the Cloud KMS key from the prerequisites,
  then the three-tier PKI and the policies `jwt/gcp-0`'s roles bind. The
  management stack rehydrates the store from its newest snapshot on every
  deploy.
- **`gcp/gke/init`**, whose own script drives the GKE bootstrap end to end:
  stage 1 creates the cluster with a private control plane and the static spot
  node pool; stage 2 installs Cilium — which displaces GKE's CNI via
  `cni.exclusive` and replaces kube-proxy — then the Flux Operator and a
  `FluxInstance` pointed at your fork; stage 3 seeds secrets and OIDC.
- **`shared/aws-gcp-federation`** has no ordering edge in either direction,
  by design, so Terramate is free to place it anywhere in the run. See
  prerequisite 4 above for why an early `AccessDenied` is expected rather than a
  stuck deploy.

{{< callout type="info" >}}
`gcp/gke/configure` is applied twice — once by `gke/init`'s stage 2, which shells
into it, and once as its own stack when Terramate reaches it. The second apply is
a no-op, so this is waste rather than breakage, but it is why the run reports one
more stack than you might expect.
{{< /callout >}}

{{< callout type="warning" >}}
**On the first deploy of the primary cloud, `gke/init` fails at its last job although
everything applied.** `stage5-verify-openbao-oidc` checks OpenBao's OIDC client against
ZITADEL, which Flux has not started yet, so it reads `auth/oidc/config`, times out and
exits `2`. Terramate stops there, so the standalone `gke/configure` run never happens.
Run it, wait for ZITADEL, then re-run `gke/init` so its IdP and OIDC steps converge:

```bash
TM_CLOUD=gcp terramate -C opentofu/gcp/gke/configure script run deploy
flux get kustomizations zitadel -n flux-system --watch   # until Ready
TM_CLOUD=gcp terramate -C opentofu/gcp/gke/init script run deploy
```
{{< /callout >}}

`flux_git_ref` defaults to `refs/heads/main`. Only override it to test an
unmerged branch — and remember the branch is deleted when its PR merges, which
404s the cluster's Git source until you restore it:

```bash
TM_CLOUD=gcp TF_VAR_flux_git_ref='refs/heads/my-branch' \
  terramate script run deploy
```

## Single sign-on

`aws-0` hosts ZITADEL (AWS is the primary cloud), restored from the
`zitadel-pre-destroy` alias, and `gcp-0` consumes it; the deploy's last job registers the
Google IdP and the OIDC clients. The seed must be the directory's newest generation, or the stored
admin PAT and client ids no longer match it
([Restore a database]({{< relref "/docs/guides/restore-a-database.md" >}})). What is left by hand — granting yourself admin, the Google
redirect URI, and a re-run when the deploy printed `[warn] … re-run it by hand` —
is in [Set up single sign-on]({{< relref "/docs/get-started/sso.md" >}}).
A restored directory may have no admin PAT, in which case every sync fails until
you mint one; the recovery is on that page.

## Rebuilding gcp-0 as the primary

When `gcp-0` takes over from a torn-down `aws-0`, make three choices before the deploy:

| Choice | Pick | What it costs |
|---|---|---|
| ZITADEL seed | The newest generation, frozen as a dated seed ([how]({{< relref "/docs/guides/restore-a-database.md" >}})) | Nothing. An older seed breaks the stored PAT and client ids |
| OpenBao snapshot | The newest `-gcpckms.snap`: deploy with `OPENBAO_SNAPSHOT_SKIP_FOREIGN_SEAL=true` | The secrets written on `aws-0` after that snapshot. Newer `-awskms.snap` objects cannot be unwrapped here, so write those secrets again |
| The flip | `git revert` of the previous primary-cloud flip, plus the fences in ai-native-ref, runlore and runlore-kb | Repositories that require `maku/merge-gate` cannot merge their fence while no factory is live: an admin merge is needed |

Whatever `aws-0` wrote after the newest `-gcpckms.snap` is lost, so write those
secrets again after the deploy. The full rehydrate rules are in
[OpenBao cross-cloud failover]({{< relref "/docs/guides/openbao-cross-cloud-failover.md" >}}).
The gates the flip changes are listed in
[Migrate the identity provider]({{< relref "/docs/guides/migrate-the-identity-provider.md" >}}).

## Verify

The control plane has a **private endpoint**, so the tailnet must be up first.

```bash
tailscale status                     # subnet router should be visible
gcloud container clusters get-credentials gcp-0 \
  --zone europe-west4-a --project <your-project>

kubectl get nodes
flux get all
```

A healthy result: nodes `Ready` with Cilium as the only CNI, and every
Kustomization reconciled. Reaching OpenBao and everything else private works
the same way as on AWS — see
[Access]({{< relref "/docs/get-started/access.md" >}}). If gateways report `Waiting for controller`, see
[Troubleshooting]({{< relref "/docs/guides/troubleshooting.md" >}}) — cilium-operator
probes the Gateway API CRDs once at startup and disables its controller
permanently if any are missing.

## What Flux reconciles here

Nearly everything `aws-0` runs:

| Layer | On `gcp-0` |
|---|---|
| Foundations | namespaces, CRDs, Flux, Crossplane with `provider-gcp` |
| Security | cert-manager, External Secrets, Kyverno, Tailscale operator, ZITADEL (primary cloud) |
| Infrastructure | Cilium policies and Hubble UI route, Gateway API, both external-dns instances, ComputeClasses, CloudNativePG with the Barman Cloud plugin, KEDA, Atlas Operator |
| Observability | VictoriaMetrics, VictoriaLogs, VictoriaTraces, Grafana, the Kubernetes event exporter, RunLore |
| Tooling | Headlamp (behind its auth proxy), Harbor, Homepage, PEV2 |
| AI platform | `ai-gateway` and `agent-platform` from ai-native-ref; `llm-platform` suspended |
| Applications | the `platform` and `demo` stacks |

What it does **not** run: `flux-previews` (previews belong to one cluster), the
`loggen` log generator (a demo for `aws-0`), and its own `metrics-server` (GKE
ships one as a managed addon). The full comparison,
including what each gap needs, is on
[Cloud support]({{< relref "/docs/platform/foundations/cloud-support.md" >}}).

## Teardown

```bash
cd opentofu
TM_CLOUD=gcp TM_DESTROY_CONFIRMED=true terramate script run --reverse destroy
```

Then confirm against the provider rather than trusting the exit code — a
Terramate destroy can exit 0 while refusing to run:

```bash
gcloud container clusters list --project <your-project>
gcloud compute instances list --project <your-project>
gcloud compute forwarding-rules list --project <your-project>
gcloud compute disks list --project <your-project>
gcloud compute addresses list --project <your-project>
```

All five should be empty. The state bucket, the KMS key ring and the federation
stack survive on purpose — see above.
