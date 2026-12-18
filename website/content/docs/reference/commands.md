---
title: Commands
weight: 30
description: The commands used day to day, verified to exist against the scripts and Terramate workflows in this repository.
lastVerified: 2026-12-18
---

Every command below is either a `task` entry point, a Terramate script defined
in a `workflows.tm.hcl` file, a script in `scripts/`, or a standard
`flux`/`kubectl`/`bao` invocation.

`gcp-0` is the only live cluster (`primary_cloud = "gcp"` in
`opentofu/config.tm.hcl`), so most invocations below need `TM_CLOUD=gcp`. The
`aws-0` forms stay documented for a rebuild.

## Task (the entry point)

`task` ([go-task](https://taskfile.dev/)) is the one entry point for the
repository's scripts ([ADR-0039]({{< relref "/docs/decisions/0039-go-task-as-the-entry-point.md" >}})):
`taskfile.yaml` at the root, one included taskfile per `scripts/` area. `task
--list` prints every task with its description.

| Namespace | Tasks | Use |
|---|---|---|
| (root) | `check` | every `scripts/ci` gate CI runs, in one command — the evidence to cite before a PR |
| `ai:` | `ai:overlay` | verify the pinned ai-native-ref artifact (cosign) and lay it over the gitignored AI paths. Run it first: every gate reads those paths |
| `agent:` | `agent:run` | ask [Maku](https://maku.build)'s factory for one AgentRun. Needs `maku login` and `AI_NATIVE_REF_DIR` pointing at an ai-native-ref checkout, where the script lives |
| `ci:` | `validate`, `test`, `shellcheck`, `links`, `doc-claims`, `doc-paths`, `idp-topology`, `openbao-policies`, `policy-gates`, `workflow-secrets`, `vmrules`, `alertmanager`, `vector-vrl` | one CI gate each; `ci:vector-vrl` needs Docker |
| `docs:` | `export-diagrams`, `diagram-icons` | regenerate the site's SVGs from `docs/architecture/*.drawio`; audit the icon library |
| `ops:aws:`, `ops:gcp:` | teardown sweeps, `ops:gcp:adopt-custom-roles`, `ops:gcp:adopt-workforce-pool` | clean up what a destroy leaves; adopt the GCP objects that survive a teardown so a rebuild reuses them |
| `ops:github:` | `agent-branch-ruleset`, `agent-merge-ruleset` | apply the [agent rulesets]({{< relref "/docs/reference/ci-workflows.md#rulesets-what-agents-may-touch" >}}) to a repository |
| `ops:k8s:` | `cnpg-promote-seed`, `cnpg-prepare-restore` | freeze a database archive as a restore seed ([Restore a database]({{< relref "/docs/guides/restore-a-database.md" >}})) |
| `ops:` | `ops:teardown`, `ops:demo:load`, `ops:demo:cleanup-benchmark-images` | the full teardown with its retries and cloud check; the image-gallery demo |
| `provision:` | `openbao-snapshot`, `secret-store`, `zitadel-idp`, `zitadel-oidc-clients` | back up or restore OpenBao; inspect the cloud secret store; register the identity provider and OIDC clients |

```bash
task ai:overlay && task check      # what CI runs, locally
task ops:teardown                  # destroy, sweep, retry, verify
task --list                        # everything else
```

## Terramate / OpenTofu

```bash
terramate script run init            # Initialize all stacks
terramate script run preview         # Preview changes
terramate script run deploy          # Deploy platform
terramate script run drift detect    # Check drift

# Individual stack
cd opentofu/aws/<stack>   # network, eks/init, eks/configure, openbao/{lineage,cluster,management}, llm-platform
cd opentofu/gcp/<stack>   # network, gke/init, gke/configure, openbao/{lineage,cluster,management}, workforce-identity
cd opentofu/shared/<stack>  # tailscale, aws-gcp-federation
tofu plan -var-file=variables.tfvars
tofu apply -var-file=variables.tfvars
```

**`TM_CLOUD` picks the cloud**, and defaults to `aws`. Both clouds share one
Terramate run order; this is what stops an AWS deploy building GCP as a side
effect, and a GCP deploy rebuilding `aws-0`:

```bash
terramate script run deploy                    # aws alone (the default)
TM_CLOUD=gcp     terramate script run deploy   # gcp alone; AWS stacks echo [skip]
TM_CLOUD=aws,gcp terramate script run deploy   # both
TM_CLOUD=all     terramate script run deploy   # every lane there is
```

A comma list, so a third cloud needs no new keyword. Stacks under
`opentofu/shared/` are owned by neither cloud and run under every value.

## Environment gates (`TM_*`)

Seven environment variables decide what a Terramate run is allowed to do. Six of
them protect something; **their polarity is not uniform**, so read the `=true`
column rather than guessing from the name. `TM_OPENBAO_SKIP_SNAPSHOT` is the odd
one out: it is the only gate where `true` *removes* a safety step rather than
authorising an action.

All six boolean gates compare against the exact string `true`. `TRUE`, `1` and
`yes` all read as unset — for the four destroy gates that means "stay skipped",
which is the safe direction; for the two `=true`-to-act gates it means "keep the
default behaviour".

| Variable | `=true` | unset (the default) | Gates |
|---|---|---|---|
| `TM_CLOUD` | *not a boolean* — a comma list of lanes, or `all` | `aws`: AWS stacks run, GCP stacks echo `[skip]` and exit 0, `opentofu/shared/**` runs under every value | Every `tofu` call, via `scripts/provision/tm-provisioner.sh` behind `global.provisioner`; plus the non-tofu jobs that carry `--tm-run` or `${global.cloud_gate}` |
| `TM_LLM_PLATFORM_ENABLED` | the stack's `deploy`/`preview`/`drift detect`/`destroy` run | `[skip]`, exit 0 — the platform is never built by a bare `terramate script run deploy` | `opentofu/aws/llm-platform/workflows.tm.hcl` |
| `TM_DESTROY_CONFIRMED` | the y/n prompt is bypassed (this is the CI escape hatch) | prompts once on `/dev/tty`, cached 10 min so `--reverse destroy` asks once; **exits 1** when there is no tty | `scripts/ops/teardown/terramate-destroy-confirm.sh`, called first by every stack's `destroy` |
| `TM_LINEAGE_DESTROY` | the four lineage-bearing stacks are destroyed | `[skip]`, exit 0 — a `--reverse destroy` sweep leaves the seal key, both snapshot buckets, the PKI mount and the JWT auth mounts standing | `destroy` in `opentofu/aws/openbao/{lineage,management}` and `opentofu/gcp/openbao/{lineage,management}` |
| `TM_OPENBAO_SKIP_SNAPSHOT` | **inverted** — the CA fetch and the pre-destroy raft snapshot are skipped, and everything written since the last scheduled snapshot is lost | the snapshot is taken, and a failure aborts the destroy rather than stranding a node's data | `destroy` in `opentofu/{aws,gcp}/openbao/cluster`, and the `pre-destroy-snapshot` subcommand of `scripts/provision/openbao-config.sh` |
| `TM_TAILNET_DESTROY` | the tailnet-wide singletons are destroyed | `[skip]`, exit 0 — tearing down one cloud does not remove tailnet access for the other | `destroy` in `opentofu/shared/tailscale/workflows.tm.hcl` |
| `TM_FEDERATION_DESTROY` | the AWS↔GCP OIDC provider and role are destroyed | `[skip]`, exit 0 — `gcp-0`'s cert-manager and external-dns-public keep working | `destroy` in `opentofu/shared/aws-gcp-federation/workflows.tm.hcl` |

One related gate is read by a script rather than a stack, so it carries no `TM_`
prefix. It is **inverted**, like `TM_OPENBAO_SKIP_SNAPSHOT`:

| Variable | `=true` | unset (the default) | Gates |
|---|---|---|---|
| `CNPG_SKIP_PRE_DESTROY_SEED` | **inverted** — no pre-destroy seed is taken; the `<app>-pre-destroy` aliases keep the previous teardown's data and everything written since is lost | every SQLInstance with a `backup` block is promoted to a dated seed and its alias refreshed; a failed seed warns and the destroy continues | `scripts/ops/k8s/cnpg-pre-destroy-seed.sh`, called by `scripts/ops/aws/eks-prepare-destroy.sh` and by the GKE destroy's `stage2-seed-databases` job |

Three consequences worth stating outright:

- **A guarded destroy exits 0 when it skips.** That is deliberate — a
  `--reverse destroy` sweep must carry on to the next stack — so a teardown can
  report success having deliberately kept the expensive things. Verify against
  the provider afterwards (see the GKE teardown below) rather than trusting the
  exit code.
- **The gates define the standard teardown's kept-by-design set.** A bare
  `--reverse destroy` keeps the seal key and every snapshot (the four
  lineage-bearing stacks), the tailnet singletons, and the federation — and the
  platform convention additionally keeps the VPC and the `priv.aws.ogenki.io`
  private zone by *not* walking `aws/network`, which no gate protects. The
  full [AWS teardown]({{< relref "/docs/get-started/aws/teardown.md" >}}) table
  is the authority on what a walk destroys and what it keeps.
- **`TM_LINEAGE_DESTROY=true` is not sufficient on AWS.** Past the gate, the
  seal key carries `prevent_destroy` in `opentofu/aws/openbao/lineage/kms.tf`;
  removing that lifecycle block is a second, deliberate act. Destroying the
  lineage makes every snapshot — including the GCS mirror — permanently
  unreadable.

`TM_GCP_ENABLED` is **retired**. It was half of a two-knob scheme
(`TM_GCP_ENABLED=true` to turn GCP on, `--no-tags=aws` to turn AWS off) that
`TM_CLOUD` replaced; it is inert today and appears only in archived plans under
`docs/superpowers/plans/`.

## EKS deploy (two-stage bootstrap, five jobs)

Defined in `opentofu/aws/eks/init/workflows.tm.hcl`, run in this order:

| Job | Does |
|---|---|
| `stage1-infrastructure` | the cluster, with the temporary VPC-CNI |
| `stage2-cilium-and-flux` | disables VPC-CNI and kube-proxy, installs Cilium, then Flux |
| `stage3-recycle-bootstrap-nodes` | recycles Stage 1 nodes whose ENIs predate Cilium — a no-op once they use prefix delegation |
| `stage4-oidc-clients` | registers the OIDC clients, this cluster's and any consumer's, and reconciles OpenBao's; a failure only warns |
| `stage5-verify-openbao-oidc` | halts the deploy when OpenBao's OIDC client disagrees with the store or ZITADEL |

`terramate script run deploy` from `opentofu/` already covers this stack, so
these are the targeted forms — useful for re-running one stage after a failure,
never required by the normal flow:

```bash
cd opentofu/aws/eks/init
terramate script run deploy                     # both stages
terramate script run deploy-stage1               # Stage 1 only

# Feature-branch testing — point Flux at a branch instead of main
TF_VAR_flux_git_ref='refs/heads/my-branch' terramate script run deploy
```

`EKS Full Destroy` runs the reverse order: `prepare-destroy` →
`stage2-destroy-addons` → `stage1-destroy-cluster`.

The exact invocation of the **full AWS walk** (permanent teardown; it deletes the VPC and the
private zone too — see the [AWS teardown]({{< relref "/docs/get-started/aws/teardown.md" >}})
kept-by-design table):

```bash
cd opentofu
TM_CLOUD=aws TM_DESTROY_CONFIRMED=true terramate script run --reverse destroy
```

Always `--reverse`. A forward `terramate script run destroy` reaches `aws/network` before the
cluster: it destroys the VPC endpoints and the NAT gateway under a running EKS cluster, then
fails on subnet dependencies.

## GKE deploy (five-job bootstrap)

Defined in `opentofu/gcp/gke/init/workflows.tm.hcl`. Not the EKS two-stage
shape — GKE needs no CNI swap, since Cilium's `cni.exclusive` displaces GKE's
config directly — but it does need two bootstrap jobs EKS doesn't:

1. **`stage0-seed-secrets`** — seeds generated secrets *before* the cluster
   exists, so CNPG and Harbor never mint a password nobody holds.
2. **`stage1-cluster`** — the GKE cluster, static spot node pool and Workload
   Identity.
3. **`stage2-cilium-and-flux`** — Gateway API CRDs, then Cilium and Flux.
4. **`stage3-secrets-and-oidc`** — grants External Secrets its per-secret
   access, and registers OIDC clients if this cluster hosts the IdP.
5. **`stage5-verify-openbao-oidc`** — fails the deploy when a hosting `gcp-0`'s
   OpenBao OIDC client disagrees with the store, or ZITADEL no longer knows it.
   It keeps `aws-0`'s job name so one contract suite guards both clouds.

```bash
cd opentofu/gcp/gke/init
TM_CLOUD=gcp terramate script run deploy          # all five jobs
TM_CLOUD=gcp terramate script run deploy-stage1   # stage1-cluster only

TM_CLOUD=gcp TF_VAR_flux_git_ref='refs/heads/my-branch' \
  terramate script run deploy
```

Teardown, then verify against the provider — a Terramate destroy can exit 0
while refusing to run:

```bash
cd opentofu
TM_CLOUD=gcp TM_DESTROY_CONFIRMED=true terramate script run --reverse destroy

gcloud container clusters list --project <project>
gcloud compute instances list --project <project>
gcloud compute forwarding-rules list --project <project>
gcloud compute disks list --project <project>
gcloud compute addresses list --project <project>
```

`scripts/ops/teardown/teardown.sh` does both, sweeps GKE's LoadBalancer
leftovers, and retries once while the VPC stands. A non-zero terramate exit
beside `cloud: clean` comes from that retry failing on already-destroyed stacks
(typically `opentofu/gcp/openbao/cluster`'s snapshot of a gone node): re-run
with `TM_OPENBAO_SKIP_SNAPSHOT=true` only if the first pass's snapshot succeeded.

## Opt-in stacks

`opentofu/aws/llm-platform/` is tagged `opt-in` (see `opentofu/aws/llm-platform/workflows.tm.hcl`):
its `deploy`/`preview`/`drift detect`/`destroy` scripts no-op unless enabled.

```bash
# Default: skipped
terramate script run deploy

# Opt-in for one invocation, any depth
TM_LLM_PLATFORM_ENABLED=true terramate script run deploy

# Target only this stack
TM_LLM_PLATFORM_ENABLED=true terramate -C opentofu/aws/llm-platform script run deploy

# CI / audit path — filter by tag, no env var needed
terramate script run --no-tags=opt-in deploy
terramate script run --tags=opt-in    deploy
```

The Kubernetes side of the LLM platform has its own gate — see
[Repository Layout § Opt-in surfaces]({{< relref "/docs/reference/repository-layout.md" >}}).
`TM_LLM_PLATFORM_ENABLED` is one of seven `TM_*` gates; the rest, and their
polarities, are in [§ Environment gates](#environment-gates-tm_) above.

## Cluster access

Both API endpoints are private, so the Tailscale subnet router has to be up
first (`tailscale status`).

```bash
# gcp-0 (live)
gcloud container clusters get-credentials gcp-0 \
  --zone europe-west4-a --project <project>

# aws-0 (when rebuilt)
aws eks update-kubeconfig --region eu-west-3 --name aws-0

flux get all
flux suspend kustomization --all
flux resume kustomization --all
```

## OpenBao

```bash
# aws-0 (when rebuilt)
export VAULT_ADDR=https://bao.priv.aws.ogenki.io:8200
export VAULT_CACERT=opentofu/aws/openbao/management/.tls/ca.pem   # written by openbao-config.sh ca
bao status
bao login -method=userpass username=admin

# The admin password is generated by the management stack:
aws secretsmanager get-secret-value \
  --secret-id openbao/cloud-native-ref/users/admin \
  --query SecretString --output text | jq
```

```bash
# gcp-0 — no userpass here; authenticate with the root token itself
export VAULT_ADDR=https://bao.priv.gcp.ogenki.io:8200
export VAULT_CACERT=opentofu/gcp/openbao/management/.tls/ca.pem
bao status

gcloud secrets versions access latest \
  --secret openbao-priv-gcp-root-token --project <project> | jq -r .token
```

## Validation (run these before claiming anything is done)

```bash
task ai:overlay && task check        # every scripts/ci gate CI runs, in one command
tofu validate
trivy config --exit-code=1 --ignorefile=./.trivyignore.yaml .
./scripts/ci/validate-manifests.sh   # renders the repo the way Flux does, then gates it
./scripts/ci/validate-links.sh       # resolves every relative Markdown link
./scripts/ci/validate-doc-claims.sh  # docs still agree with config (.doc-claims.yaml)
kubectl get nodes && kubectl get pods --all-namespaces
flux get all
```

See [CI Workflows]({{< relref "/docs/reference/ci-workflows.md" >}}) for what
each gate actually checks.

## Scripts (`scripts/`)

| Script | Purpose |
|--------|---------|
| `validate-manifests.sh` | Renders the repo (Kustomize + `helm template`) and gates it with `flux schema validate`, Polaris, the gcp-0 cloud-shape and ZITADEL-floor invariants, and the Alertmanager template render |
| `validate-links.sh` | Resolves every relative Markdown link in the repository |
| `validate-doc-claims.sh` | Checks the claims pinned in `.doc-claims.yaml` against the configuration they describe |
| `verify-doc-paths.sh` | Asserts that every backticked repository path named in the docs still exists |
| `scripts/provision/openbao-config.sh` | OpenBao CA / config helper (`ca`, and other subcommands) |
| `scripts/provision/openbao-snapshot.sh` | OpenBao Raft snapshot automation (`task provision:openbao-snapshot`) |
| `scripts/provision/openbao-oidc-check.sh` | Checks OpenBao's OIDC client against the secret store and ZITADEL; run as the deploy's `stage5-verify-openbao-oidc` job |
| `scripts/provision/secret-store.sh` | Inspects and seeds the cloud secret store backing External Secrets (`check`, `seed`, `migrate-aws`; `task provision:secret-store`) |
| `terramate-destroy-confirm.sh` | Single y/n prompt every stack's destroy script calls first, cached so `--reverse destroy` asks once |
| `eks-prepare-destroy.sh` | Pre-destroy EKS cleanup — suspends Flux, disables blocking webhooks, sweeps orphaned EBS volumes; the CSI volume reclaim itself moved to `reclaim-csi-volumes.sh` |
| `eks-recycle-bootstrap-nodes.sh` | Recycles Stage 1 node-group nodes so they pick up Cilium prefix delegation |
| `scripts/ops/k8s/reclaim-csi-volumes.sh` | Reclaims CSI-provisioned volumes before a cluster destroy — cloud-neutral, called by both teardown paths |
| `scripts/ops/teardown/destroy-stage2.sh` | Graceful-then-reconcile teardown of either cloud's `configure` stack, never gating the cluster delete |
| `scripts/ops/aws/sweep-teardown-blockers.sh` | Clears the two things that make `tofu destroy` fail and Terraform never owned — ExternalDNS Route53 records and the EKS-managed cluster security group. The destroy's `stage0` job |
| `scripts/ops/aws/sweep-orphaned-volumes.sh` | Deletes EBS volumes orphaned by earlier teardown runs (`available`, tagged for the named cluster). The destroy's `stage3` job; by hand it is a dry run unless `--apply` |
| `scripts/ops/gcp/purge-dns-records.sh` | Empties a Cloud DNS zone of external-dns leftovers so `tofu destroy` can delete it |
| `scripts/docs/export-diagrams.sh` | Exports `.drawio` architecture diagrams to SVG |
| `scripts/ops/demo/cleanup-benchmark-images.sh` | Cleans up images left behind by the image-gallery/benchmark scripts |
| `scripts/ops/demo/load.sh` | Runs an image-gallery load-generator scenario in-cluster (`browse`, `upload`, `mixed`, `steady`, `incident`) from the suspended `image-gallery-loadgen` CronJob |
| `test-flux-schema.sh` | Quarantined, never run: it asserts bundle filenames the render has outgrown. See `scripts/ci/tests/quarantine/README.md` |
| `test-vector-vrl.sh` / `validate-vector-vrl.sh` / `vector-vrl-tests/` | Validate the Vector log-parsing configuration |
