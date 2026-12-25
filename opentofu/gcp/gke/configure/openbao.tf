# This cluster's JWT auth mount on the OpenBao its Service points at. Same
# shape as opentofu/aws/eks/configure/openbao.tf -- read the rationale there.
# GKE's issuer is deterministic from project/zone/name, so this COULD live in
# the management stack; it lives here for symmetry, so "where is a cluster's
# auth mount created" has one answer.
resource "vault_jwt_auth_backend" "cluster" {
  path               = "jwt/${var.cluster_name}"
  type               = "jwt"
  description        = "Kubernetes ServiceAccount tokens from cluster ${var.cluster_name}"
  oidc_discovery_url = local.oidc_issuer_url
  bound_issuer       = local.oidc_issuer_url

  # No mount `tune` -- see the note in opentofu/aws/eks/configure/openbao.tf:
  # in provider v5 it is a list(object) attribute with eight non-optional
  # fields, so block syntax is invalid and a partial object is rejected. The
  # roles below bound TTL and token type instead.
}

locals {
  openbao_roles = {
    cert-manager = {
      service_account = "cert-manager"
      namespace       = "security"
      policies        = ["cert-manager"]
    }
    external-secrets = {
      service_account = "external-secrets"
      namespace       = "security"
      # Parity with aws-0. Defined by opentofu/gcp/openbao/management through the
      # shared openbao-store-of-record module, and referenced here by name.
      # Read-only over `platform/` and `apps/`.
      policies = ["default", "external-secrets"]
    }
    openbao-snapshot = {
      service_account = "openbao-snapshot"
      namespace       = "security"
      policies        = ["snapshot"]
    }
    agents-secrets = {
      service_account = "agents-secrets"
      namespace       = "agent-system"
      # SP1 S9, SP2 P38: the agent-system SecretStore, the `agents` mount only.
      policies = ["default", "agents-secrets"]
    }
    merge-gate-secrets = {
      service_account = "merge-gate-secrets"
      namespace       = "merge-gate"
      # SP3: policy-bot's store, the merge-gate mount and nothing else (R44).
      policies = ["default", "merge-gate-secrets"]
    }
    ai-gateway-keys = {
      service_account = "ai-gateway-keys"
      namespace       = "ai-gateway"
      # Writes generated client keys under platform/ai-gateway/clients/ only (S10).
      policies = ["default", "ai-gateway-keys"]
    }
  }
}

resource "vault_jwt_auth_backend_role" "cluster" {
  for_each = local.openbao_roles

  backend         = vault_jwt_auth_backend.cluster.path
  role_name       = each.key
  role_type       = "jwt"
  bound_audiences = [var.openbao_jwt_audience]
  bound_subject   = "system:serviceaccount:${each.value.namespace}:${each.value.service_account}"
  user_claim      = "sub"
  token_policies  = each.value.policies
  token_ttl       = 600
  token_max_ttl   = 1200

  # Service tokens, which is what a workload wants: revocable and leased. Set
  # per role rather than on the mount -- see the note about `tune` above.
  #
  # `service`, not `default-service`: the latter only sets the DEFAULT, so a
  # client passing `token_type=batch` on login would get an unrevocable,
  # non-leased token and the enforcement this comment describes would not exist.
  # `service` refuses the request instead. This mount's clients are
  # `cert-manager`, `external-secrets`, `openbao-snapshot`, `agents-secrets`,
  # `merge-gate-secrets` and `ai-gateway-keys` -- a compromised ServiceAccount token for any of them could otherwise mint a
  # token no operator can revoke. Same value, and the same reason, as the AWS
  # twin in opentofu/aws/eks/configure/openbao.tf -- the two must not drift.
  token_type = "service"
}
