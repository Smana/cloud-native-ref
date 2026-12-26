---
title: CI Workflows
weight: 40
description: Every GitHub Actions job, what it runs, which eight checks block a merge, and the rulesets that keep agents off main — verified against .github/ and the GitHub API.
lastVerified: 2026-12-18
---

CI never applies changes to a cluster. It validates, scans and publishes;
[Flux]({{< relref "/docs/platform/gitops/_index.md" >}}) owns delivery from
`main`. Ten workflow files live in `.github/workflows/`, and **eight checks can
block a merge**: the six jobs of `ci.yaml` plus the two variants of the Vector
log-parsing validation.

![The CI pipeline: a pull request fans into ci.yaml's jobs and, when their paths change, the path-filtered workflows that are not required checks; the required checks gate the merge under enforce_admins; after the merge three independent consumers read main — Flux reconciles the cluster, docs.yml publishes the site, and build-container-images pushes to ghcr.io](/images/diagrams/ci-pipeline.svg)

## What blocks a merge

Branch protection on `main` requires these eight contexts, and nothing else:

| Check | Workflow | What it runs |
|---|---|---|
| **Pre-commit checks** 🛃 | `ci.yaml` | every pre-commit hook over the whole tree, then the OpenBao module and AWS↔GCP federation stack tests |
| **Security scanning** 🔒 | `ci.yaml` | Trivy, Checkov, TruffleHog → SARIF |
| **Kubernetes validation** ☸ | `ci.yaml` | every test suite (`task ci:test`), the merge-gate invariants, then `./scripts/ci/validate-manifests.sh` (`task ci:validate`) |
| **Rendered manifest diff** 📝 | `ci.yaml` | renders head vs merge-base, posts a PR comment — the *job* must succeed, the diff's **content** never fails it |
| **Check the shell scripts** 💻 | `ci.yaml` | `shellcheck -x -S warning` over `scripts/**/*.sh` |
| **Check the documentation links** 🔗 | `ci.yaml` | links, doc claims, identity-provider topology, OpenBao policy parity |
| **Validate Vector Log Parsing Configuration (vlsingle)** | `vector-config-validation.yml` | the Vector VRL rules, composed for the single-node VictoriaLogs |
| **Validate Vector Log Parsing Configuration (vlcluster)** | `vector-config-validation.yml` | the same rules, composed for the VictoriaLogs cluster |

Four protection settings matter as much as the list:

| Setting | Value | Consequence |
|---|---|---|
| `strict` | `false` | A conflict-free branch merges on green **without** being up to date with `main`. A *semantic* conflict (two PRs that each pass alone and break combined) is caught by the next PR within minutes, because the required jobs render and validate the whole tree |
| `enforce_admins` | `true` | No `gh pr merge --admin` escape hatch, for anybody. A stuck check gets re-run, not bypassed |
| Required approving reviews | `0` | The gates are mechanical, not social — which is why they have to be trustworthy |
| Conversation resolution | required | An open review thread blocks the merge, automatic merges included |

None of these lives in a file, so nothing in CI can catch them drifting —
`.doc-claims.yaml` reads repository config, not the GitHub API. Re-read them
rather than trusting the prose:

```bash
gh api repos/Smana/cloud-native-ref/branches/main/protection \
  --jq '{checks: .required_status_checks.contexts, strict: .required_status_checks.strict, admins: .enforce_admins.enabled}'
```

### Why the Vector check has no path filter

A required check must report on **every** pull request. A path-filtered workflow
simply does not run on a PR that misses the filter, and GitHub never reads "did
not run" as "passed": the check waits at *Expected* forever and the PR is
blocked. So `vector-config-validation.yml` runs on every pull request — yq and
two `docker run`s, well under a minute, in parallel with a pipeline that takes
two to three. Only its `push` trigger keeps a path filter, because there it is a
notification and nothing waits on it.

## Rulesets: what agents may touch

Alongside the classic protection, three repository rulesets keep the
[Maku](https://maku.build) agents that work on this repository off `main`. The
table is the live state, as `gh api repos/Smana/cloud-native-ref/rulesets`
reports it:

| Ruleset | Covers | Restricts | Bypassed by |
|---|---|---|---|
| `agent-branches` | every branch **except** `agent/**`, `main` and `revert-*` | creation, update, deletion | the human repository roles (admin, maintain, write) and Renovate |
| `agent-merge` | `main` and `revert-*` | creation, update, deletion, and requires the **`maku/merge-gate`** status from the merger App | the human roles, Renovate and the merger App |
| `agent-tags` | every tag | creation, update, deletion | the human roles and Renovate |

Their JSON lives in `.github/rulesets/`, and the scripts in
`scripts/ops/github/` apply it idempotently, adding the bypass list (App ids
exist only per installation). The JSON is not a byte-for-byte copy of the live
state:

- `agent-merge.json` and `agent-branches.json` also move the merger App's
  `maku/codify-*` and `factory/promote-*` branches from the first ruleset to the
  second; the next run of the scripts applies that.
- The `maku/merge-gate` required-status rule is not in `agent-merge.json` and
  the script does not add it: it is set on the live ruleset alongside Maku's
  installation. Re-running the script replaces the ruleset with the JSON, so
  check the rule is still there afterwards.
- `agent-merge-gate.json` still names the earlier `policy-bot: main` check and
  is not a live ruleset.

```mermaid
flowchart LR
  agent["Agent run<br/>(agents App)"] -->|"push agent/**"| pr["Pull request"]
  pr --> classic["8 required checks<br/>(branch protection)"]
  pr --> gate["maku/merge-gate<br/>(merger App's status)"]
  classic --> merger["Merger App merges"]
  gate --> merger
  merger --> main[("main")]
  human["Human PR"] --> classic
  classic -->|"human roles bypass<br/>the ruleset"| main
```

The effect, branch by branch:

- **An agent can only push its own branches.** The agents' App is on no bypass
  list, so `agent/**` is the one namespace it can create or update. It cannot
  update `main`, so it cannot merge.
- **Only the merger App merges agent work**, and only once Maku's merge gate
  reports `maku/merge-gate` on the PR. Which kinds of change the gate may merge
  on its own is declared in `.github/maku.yaml` (`mergePolicies`), read
  from the default branch.
- **Human PRs never wait for the merge gate.** The human roles bypass
  `agent-merge`, so a human PR merges on the eight classic checks alone.

Applying or changing one:

```bash
MERGER_APP_ID=<id> ./scripts/ops/github/agent-merge-ruleset.sh Smana/cloud-native-ref   # first: main is never uncovered
./scripts/ops/github/agent-branch-ruleset.sh Smana/cloud-native-ref                     # agent-branches and agent-tags
```

`scripts/ci/tests/test-agent-{branch,merge}-ruleset.sh` pin the JSON and the
scripts against a stubbed `gh`; no test contacts GitHub. Read the live state
back after any change:

```bash
gh api repos/Smana/cloud-native-ref/rulesets --jq '.[].name'
gh api repos/Smana/cloud-native-ref/rulesets/<id> --jq '.rules'
```

### Before an agent pushes

`.github/agent-checks.yaml` is the fast subset of CI an agent runs in its
sandbox before it pushes, each step mapped to the required check it stands in
for. Its pre-commit step, `scripts/ci/agent-pre-commit.sh`, scans only the files
changed against the base branch (CI still runs `--all-files`), skips the
Terraform hooks that need provider downloads, and copes with a sandbox's
non-executable home and sparse checkout. What a sandbox cannot run — the
Terraform hooks, the full render, the Docker suites, the Hugo build — is listed
under `ciOnly`, with the reason.

### Renovate merges itself

Patch and minor dependency updates carry `automerge: true` in
`.github/renovate.json`, so GitHub squash-merges them the moment the last
required check reports success. No human step. **Majors never automerge** and
still wait for someone, and so do the [two carve-outs](#the-two-carve-outs)
below: deployed manifests, which Maku judges, and the Grafana plugin pins.

Three properties above are what make that safe rather than reckless, and all
three have to hold:

1. The required checks are the *only* gate, and they render and validate the entire
   repository — not a diff.
2. `strict: false` means a queue of Renovate PRs does not serialize behind a
   rebase-and-rerun each.
3. GitHub's native auto-merge waits for branch protection, it does not bypass
   it. `enforce_admins` and the conversation-resolution requirement apply to an
   automatic merge exactly as they do to a manual one.

`minimumReleaseAge: "1 day"` holds each PR back a day first, so a release yanked
hours after publication never reaches `main`.

One cost is accepted knowingly: Renovate calls `0.2.x → 0.3.0` a *minor*, and
on a 0.x project that is routinely a breaking change — the semantic-router
chart restructuring its values schema is this repo's own scar. Automerge covers
those too. The answer when a package proves untrustworthy is to bound it with
`allowedVersions`, the way the two rules at the bottom of `renovate.json`
already do.

#### The two carve-outs

**Deployed manifests** (YAML under `apps`, `flux`, `infrastructure`,
`observability`, `security` and `tooling`) never automerge through Renovate, at
any update type. The required checks prove that a bump renders and validates, not
that it only changes versions: cloudnative-pg 0.29.2
([#2876](https://github.com/Smana/cloud-native-ref/pull/2876)) added `delete` on
leases to a role in a one-line diff, and every check was green. Maku's
`deps-patch` and `deps-minor` policies read the rendered manifests instead, and
hand anything but a version change to a maintainer. While they are in `shadow`,
a maintainer approves each one, and those approvals are the evidence that lets a
policy go live.

The **Grafana plugin pins** in
`observability/base/victoria-metrics-k8s-stack/vm-common-helm-values-configmap.yaml`
never automerge, at any update type. They are *tracked* from GitHub releases and
*installed* from the Grafana.com catalog, and those publish independently — a tag
can exist on GitHub days before, or without ever, reaching the catalog. Renovate
has no catalog datasource, so it cannot see the gap: the bump is green on every
required check and `CrashLoopBackOff` on the cluster, because the plugin installer is a
startup module and Grafana refuses to start rather than start without the plugin.
That takes observability → tooling → apps down with it.

It has happened twice, each time reverted, which is why the ConfigMap carries the check to run at the point someone is next asked
to accept a bump:

```bash
curl -s https://grafana.com/api/plugins/<plugin-id>/versions | jq -r '.items[].version'
```

The exclusion is matched by **file**, so a third plugin added to that same list
inherits it without anyone remembering to.

This is the shape to watch for when adding a dependency: not "is this package
risky", but **does CI observe the same source the cluster installs from?** Where
it does not, green means nothing, and the package belongs in the carve-out.

## `ci.yaml` — the six required jobs

Runs on every pull request targeting `main`, with no path filter.

### `pre-commit` 🛃

Runs every pre-commit hook over the whole tree — the general hygiene hooks,
`detect-secrets`, and `terraform_fmt`, `terraform_validate`,
`terraform_tflint` across every OpenTofu stack — then `tofu test` for the
OpenBao store-of-record module and the AWS↔GCP federation stack. `jdx/mise-action` installs
tool versions from `mise.toml`, then the job calls `pre-commit` directly —
the same command a contributor runs locally, so there is no separate
container pipeline to keep in sync.

```bash
# Reproduce the job locally
mise install
pre-commit run --all-files
```

`PCT_TFPATH=tofu` tells the pre-commit-terraform hooks to call `tofu` instead
of `terraform`. `GITHUB_TOKEN` is also set, so `tflint --init` authenticates
when it fetches its ruleset rather than hitting GitHub's anonymous rate limit.

The job first writes three placeholder certificate files into the OpenBao
cluster stack's gitignored `.tls/` directory: `tofu validate` needs those
files to exist, and the real certificates are never in Git.

### `security-scan` 🔒

Three scanners. Trivy and Checkov write SARIF, which the `sarif-upload` job
sends to the GitHub Security tab (see [Token scopes](#token-scopes)):

| Scanner | Scope | Failure mode |
|---|---|---|
| Trivy | filesystem, `CRITICAL,HIGH` | exceptions in `.trivyignore.yaml` |
| Checkov | IaC static analysis | soft-fail — reports, never blocks |
| TruffleHog | verified secrets on the PR diff | blocks on a verified finding |

### `kubernetes-validation` ☸

First `task ci:test`, which runs every suite `scripts/ci/tests/run.sh`
discovers and fails the job on any failing suite. The manifest gate runs even
then, so a failing suite never hides its verdict.

Then the hard manifest gate — `./scripts/ci/validate-manifests.sh`, as
`task ci:validate`. It renders the repository the way Flux does (every
Kustomize overlay with its `postBuild` vars substituted, every `HelmRelease`
through `helm template` with its own values and `postRenderers`), then applies
five gates to the *rendered* output:
`flux schema validate` with `skipMissingSchemas: false`, so an unknown Kind
fails the build rather than being skipped, `polaris audit`,
`assert-cloud-shape.py` (gcp-0's agent and AI-gateway renders carry GKE-shaped
values, not AWS ones), `assert-zitadel-floor.py` (every ZITADEL image is a
release at or above v4.17.3, which ADR-0056's identity choice needs), and the
Alertmanager Slack template render. `scripts/ci/ai-overlay.sh` runs first: it
verifies the pinned `ai-native-ref` artifact and lays it over the gitignored AI
paths. The AI invariants (`assert-ai-gateway.py`, `assert-agent-gateway.py`)
run in that repository's CI. See
[Validation]({{< relref "/docs/platform/gitops/validation.md" >}}) for why
the first two properties are load-bearing.

### `render-diff` 📝

Renders the PR head and the merge base and posts a sticky PR comment showing
exactly which rendered resources the change adds, modifies or removes. It is
a **required check** — the job has to succeed — but its content is
informational: a diff showing a hundred changed resources passes exactly like
a diff showing none. It exists so a reviewer sees the real effect of a values
change rather than the YAML that produced it.

### `shellcheck` 💻

`shellcheck -x -S warning` over every `scripts/**/*.sh`.

### `links` 🔗

`./scripts/ci/validate-links.sh` resolves every relative Markdown link target in
the repository: `git ls-files '*.md'`, then each `](target)` checked relative
to the file holding it. `.linkcheck-allow` exists for known pre-existing
breaks and is **currently empty** — the goal state. Never add an entry to
route around a break your own change introduced.

The same job then runs three more gates. They live in this job rather than
their own so the required-check list on `main` does not have to change:

| Gate | Fails when |
|---|---|
| `./scripts/ci/validate-doc-claims.sh` | a claim pinned in `.doc-claims.yaml` (a version, a topology fact) no longer matches the configuration it describes |
| `./scripts/ci/validate-idp-topology.sh` | anything other than exactly one cloud hosts ZITADEL ([ADR-0027]({{< relref "/docs/decisions/0027-primary-cloud-provider.md" >}})) |
| `./scripts/ci/validate-openbao-policies.sh` | a cluster's OpenBao JWT role names a policy its cloud's management stack never defines (OpenBao accepts the login and grants nothing) |

### Token scopes

Every job that checks out the PR runs PR code, so the workflow token is
`contents: read`. Write scopes sit only in jobs that never check out or run PR
code: each one downloads an artifact and hands it to a pinned action. Neither
is a required check.

| Job | Write scope | Consumes |
|---|---|---|
| `sarif-upload` | `security-events` | `security-scan`'s SARIF |
| `render-diff-comment` | `pull-requests` (same-repo PRs) | `render-diff`'s comment body |
| `notify-main-broken` | `issues` | nothing; runs on pushes to `main` only |

## The other workflows

None of these is a required check.

| Workflow | Trigger | What it does |
|---|---|---|
| `docs-check.yml` | PR touching `website/**`, `docs/architecture/**`, `mise.toml`, the ai-native-ref pin, `scripts/ci/ai-overlay.sh`, `scripts/ci/verify-doc-paths.sh`, or itself | `hugo --minify --gc --panicOnWarning`, then overlays the AI artifact and runs `./scripts/ci/verify-doc-paths.sh` (check name: *Build the documentation site* 📚) |
| `docs.yml` | push to `main` touching `website/**`, `docs/architecture/**`, `mise.toml` or itself, or manual dispatch | same build, then publishes to GitHub Pages at `cnref.ogenki.io` |
| `dead-links.yaml` | nightly, manual dispatch, and PRs touching Markdown | nightly: lychee over every external link in the Markdown docs, findings uploaded for Maku's dead-links probe. On a PR: every external target it adds or changes must answer 2xx (*External links* 🔗) |
| `rendered-proof.yaml` | every PR to `main` | renders the merge base and the head, and uploads what differs as `proof.json` for Maku (*Rendered proof* 🔏, [below](#rendered-proof)) |
| `test-contract.yaml` | PRs opened by the agents' App only | the test contract: every test an agent adds or changes fails on the base and passes at the head (*Test contract* 🧪) |
| `openbao-restore-drill.yml` | Mondays 06:00 UTC, or manual dispatch | restores the newest OpenBao snapshot on a throwaway node and checks the GCS mirror holds the same object; separately proves the `awskms` seal works from web identity alone ([OpenBao failover]({{< relref "/docs/guides/openbao-cross-cloud-failover.md" >}})) |
| `check-container-images.yml` | PR touching `container-images/**` or itself | builds a dynamic matrix over changed image directories with a read-only token — no registry login, no push |
| `build-container-images.yml` | push to `main` touching `container-images/**` or itself, or manual dispatch | builds the same matrix, logs in to GHCR, pushes, Trivy → SARIF |

### Rendered proof

`rendered-proof.yaml` tells Maku's merge policies [whether an update changes more than
versions](https://maku.build/docs/use/automation/rendered-proof/). It never blocks a merge here.

```mermaid
flowchart LR
  pr["Pull request"] --> base["Render the merge base"] & head["Render the head"]
  base & head --> cmp["rendered_proof.py"] --> json["proof.json"]
  json --> changes["changes: objects and fields that differ"]
  json --> unseen["unseen: what the render does not show"]
```

It uses the renderer of `render-diff`, with five differences:

- **A failed render fails the job.** `render-diff` only warns.
- **A release is listed as rendered only when its render is known to be what Flux deploys.**
  `scripts/ci/flux-schema/proof.py` holds the rules: values from a Secret, a version range, a chart
  from a `GitRepository`, a variable without a fixture or a chart that reads the cluster, such as with
  `lookup`, leave it out. Its next change is then `unseen`, and the job's log says why.
- **Flux variables are substituted before Helm runs**, for the clusters' Kubernetes version, as an
  upgrade and as an install.
- **A changed file that the render did not read is `unseen`.**
- **It caches nothing between runs**, so that a commit cannot forge what the next one's proof reads.

Reproduce one side: `RENDER_ONCE_DIR=$(mktemp -d) python3 scripts/ci/flux-schema/render-bundle.py <empty directory>`.

### The documentation site

`docs-check.yml` builds the site on every PR that touches it. Two things make
that build a real gate even though it is not a required check:

- **`refLinksErrorLevel: ERROR`** in `website/hugo.yaml` turns any unresolved
  internal `relref` into a build failure, so a renamed page cannot silently
  404.
- **`./scripts/ci/verify-doc-paths.sh`** asserts that every backticked
  repository path written in the site's prose still exists. It walks
  `git ls-files`, so it only sees tracked files — run it after `git add`, or
  a brand-new page passes without ever being checked.

`docs.yml` runs the same build on push and publishes Hugo's output, but its
path filter is narrower than `docs-check.yml`'s — a change to
`scripts/ci/verify-doc-paths.sh` alone triggers the PR check but not a deploy.
Its `concurrency` group never cancels an in-flight deploy: a half-published
site is worse than a slightly stale one.

### Container images

Two workflows, split by trigger so that no write scope ever reaches a pull
request. `check-container-images.yml` runs on pull requests only:
workflow-wide `contents: read`, no registry login, each changed image built
with `push: false`. It still executes the PR's Dockerfiles — with a
read-only token, the same trust class `ci.yaml` grants its pre-commit hooks
over PR code. `build-container-images.yml` runs on push to `main` and manual
dispatch — never on a pull request — and holds `packages: write` and
`security-events: write` on the `build-and-push` job that logs in to GHCR,
pushes each changed image, Trivy-scans it and uploads SARIF.

Two files rather than one with event-gated steps, because `permissions:`
cannot be conditional: a workflow triggered by `pull_request` injects every
declared scope into the PR run's token, whatever the steps gate.

Images published from `main` are tagged `main-<sha>`, `latest`, and the
image's own version read from its Dockerfile `ARG` (the `v*` tags). The four
in-repo consumers — the `openbao-snapshot` CronJob, `headlamp-plugin-app`,
`token-exchange-proxy` and `pev2` — pin that `v*` tag, which is mutable
unless GHCR version immutability is enabled for the package; nothing in
this repository deploys `latest`.

## Disabled workflows

`terramate-preview.yaml` and `terramate-drift-detection.yaml` are fully
commented out and live in `.github/workflows-disabled/`, a directory GitHub
does not execute. They were moved there rather than left in place because a
workflow file with no valid `name`/`on`/`jobs` key still gets queued and
recorded as a permanently failed run on every push.

## Pre-commit hooks

```bash
pip install pre-commit
pre-commit install
pre-commit run --all-files
```

| Group | Hooks |
|-------|-------|
| General | `trailing-whitespace`, `end-of-file-fixer`, `check-yaml`, `check-json`, `check-added-large-files`, `check-merge-conflict`, `check-case-conflict`, `check-symlinks`, `check-executables-have-shebangs`, `detect-private-key` |
| OpenTofu / Terraform | `terraform_fmt`, `terraform_validate`, `terraform_tflint` (`--tf-path=tofu`) |
| Secrets | `detect-secrets` (baseline: `.secrets.baseline`) |

`check-added-large-files` caps a file at 1000 KB, which is the constraint the
diagram export budget in `scripts/docs/export-diagrams.sh` is set below.

## Self-hosted GitHub runners

Runner scale sets run in-cluster (`tooling/base/gha-runners/`) and are **off
by default** — commented out of `tooling/aws-0/kustomization.yaml`.
When enabled they give private-endpoint access, lower latency, no egress
charges for heavy builds, and secrets via External Secrets rather than
long-lived tokens in a workflow.
