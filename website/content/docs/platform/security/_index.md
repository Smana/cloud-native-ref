---
title: Security
weight: 30
description: OpenBao's PKI and secrets engine, how External Secrets and cert-manager consume it, and the admission and network policies enforced on top.
lastVerified: 2026-12-18
---

Sign-in comes first: [Authentication]({{< relref "/docs/platform/security/authentication.md" >}})
is ZITADEL, the one identity provider every human login goes through, and
[Per-user RBAC]({{< relref "/docs/platform/security/per-user-rbac.md" >}}) is how
that identity reaches the Kubernetes API on each cloud. Then the layers, each
consuming the one before it: [OpenBao]({{< relref "/docs/platform/security/openbao.md" >}})
is the cluster's secrets and PKI backend; [Secrets]({{< relref "/docs/platform/security/secrets.md" >}})
covers where a credential lives, who may read and write it, and what a developer
writes to give an application one of its own; [PKI & Secrets]({{< relref "/docs/platform/security/pki-and-secrets.md" >}})
covers the certificate half — how cert-manager issues from the PKI — and the
bootstrap tier that stays in the cloud's managed store;
[Policies]({{< relref "/docs/platform/security/policies.md" >}})
covers what's enforced once a workload is running — Kyverno admission,
CiliumNetworkPolicy default-deny, and pod security context.

The repository's
[security policy](https://github.com/Smana/cloud-native-ref/blob/main/SECURITY.md)
covers reporting, the enforced posture in summary, and the limitations this
platform accepts as a reference implementation — including the ones it would be
more comfortable not to mention.

These pages describe how the platform *implements* security. The rules
themselves — required security-context fields, RBAC conventions, IAM
scoping — are the [Platform Constitution]({{< relref "/docs/reference/platform-constitution.md" >}});
this section links to it rather than restating it.

![Two secret paths sharing one private CA: an offline root CA signs each cloud's intermediate once with openssl, outside OpenBao, and only the intermediate's certificate and key are imported into the pki_private_issuer mount, which is then the issuer that signs every leaf certificate cert-manager requests through the openbao ClusterIssuer; alongside it, External Secrets Operator authenticates to the cloud's managed secret store (AWS Secrets Manager / GCP Secret Manager) through a ClusterSecretStore and materialises every other credential as a Kubernetes Secret](/images/diagrams/secrets-and-pki.svg)

{{< cards >}}
  {{< card link="/docs/platform/security/openbao-architecture/" title="OpenBao Architecture" icon="map" subtitle="Start here: why the store of record survives a platform destroyed nightly — the lineage, rehydrate-at-boot, cross-cloud fallback." >}}
  {{< card link="/docs/platform/security/openbao/" title="OpenBao" icon="lock-closed" subtitle="Mounts, the lineage, operator login, JWT machine auth, backup and restore, and what differs on GCP." >}}
  {{< card link="/docs/platform/security/authentication/" title="Authentication" icon="identification" subtitle="ZITADEL on the primary cloud, Google Workspace upstream, and the groups and roles claims every app reads." >}}
  {{< card link="/docs/platform/security/per-user-rbac/" title="Per-user RBAC" icon="user" subtitle="Your own identity on the Kubernetes API: OIDC on EKS, Workforce Identity Federation and a token exchange on GKE." >}}
  {{< card link="/docs/platform/security/secrets/" title="Secrets" icon="key" subtitle="Where a credential lives, who may read and write it, and how an app gets one of its own." >}}
  {{< card link="/docs/platform/security/pki-and-secrets/" title="PKI & Secrets" icon="badge-check" subtitle="The three-tier PKI chain, how cert-manager issues from it, and the bootstrap tier External Secrets syncs from the cloud's store." >}}
  {{< card link="/docs/platform/security/policies/" title="Policies" icon="shield-check" subtitle="Kyverno admission policies, CiliumNetworkPolicy default-deny, and the pod security context baseline." >}}
{{< /cards >}}
