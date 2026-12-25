stack {
  name        = "Model registry"
  description = "ECR repositories for signed model weights, and the CI role that pushes them. Persistent -- never destroyed by the default destroy script"
  id          = "1ae7030e-9b3c-47c8-9821-3261fc84bdac"
  # The GitHub OIDC provider this stack reads is created there.
  after = ["/opentofu/aws/openbao/lineage"]
  tags  = ["aws", "model-registry", "persistent"]
}
