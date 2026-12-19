# Review rules

What a reviewer of a cloud-native-ref PR (human, `/code-review`, Claude Code Review, Maku) checks.
Merging to `main` deploys: Flux applies it to gcp-0 without a further gate.

## Important — a failure here breaks the platform

| Check | Why it matters here |
|---|---|
| A Crossplane resource keeps its `xplane-*` name; a stateful OpenTofu resource keeps its address | A rename is a delete-and-create: IAM scoping breaks, data goes |
| Every new pod has a default-deny `CiliumNetworkPolicy` with explicit allows | A missing policy is open traffic. An egress rule with `toPorts` cannot reach our Gateway on either cloud |
| No credential in a manifest, value file or script | Secrets come from OpenBao through External Secrets |
| AWS workloads use EKS Pod Identity, not IRSA | ADR-0002 |
| Requests and limits, liveness and readiness probes, restricted security context | Polaris gates the rendered bundle; a manifest that skips it is wrong even if CI misses it |
| A new Flux `dependsOn` target or namespace exists on **both** clouds | One missing namespace wedges the whole dependency tree, and the render fixtures are AWS-shaped, so GCP-only breakage passes CI |
| No KCL composition edited here, no file under an AI overlay path committed | Compositions ship from `Smana/crossplane-configuration`, AI manifests from `Smana/ai-native-ref` |
| Removing a Crossplane package or XRD is split from adopting its replacement | Flux prune deletes the adopted XRD and every claim on it |
| A technology choice with a rejected alternative has an ADR | `website/content/docs/decisions/` |

## How to report

- A claim about behavior cites `file:line`. No citation, no finding.
- Say when a finding is one instance of a pattern, and list the other places.
- Style, naming, wording: **Nit**, five at most.

## Skip

Generated or vendored files: upstream CRD dumps (`crds/base/crds-*.yaml`), `**/atlas.sum`, lockfiles, the `.bundle/` render, the
gitignored AI overlay paths. Anything `task check` or CI already gates.
