variable "region" {
  type    = string
  default = "eu-west-3"
}

variable "prefix" {
  description = "ECR repository prefix; the last part of the cluster variable model_registry"
  type        = string
  default     = "xplane-models"
}

variable "models" {
  description = "One repository per catalogue file in ai-native-ref's models/ (ECR creates none on push)"
  type        = set(string)
}

variable "github_oidc_sub" {
  description = "Exact GitHub OIDC `sub` claim for main (ai-native-ref uses immutable subjects: gh api repos/Smana/ai-native-ref/actions/oidc/customization/sub)"
  type        = string
  default     = "repo:Smana@4101366/ai-native-ref@1421825316:ref:refs/heads/main"
}

variable "tags" {
  type    = map(string)
  default = { project = "cloud-native-ref", owner = "Smana" }
}
