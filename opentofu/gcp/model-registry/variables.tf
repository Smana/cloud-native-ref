variable "project_id" {
  type = string
}

variable "location" {
  type    = string
  default = "europe-west4"
}

variable "github_repository" {
  type    = string
  default = "Smana/ai-native-ref"
}

variable "github_oidc_sub" {
  description = "Exact GitHub OIDC `sub` claim for main (ai-native-ref uses immutable subjects: gh api repos/Smana/ai-native-ref/actions/oidc/customization/sub)"
  type        = string
  default     = "repo:Smana@4101366/ai-native-ref@1421825316:ref:refs/heads/main"
}

variable "labels" {
  type    = map(string)
  default = { project = "cloud-native-ref", owner = "smana" }
}
