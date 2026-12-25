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

variable "github_repository" {
  type    = string
  default = "Smana/ai-native-ref"
}

variable "tags" {
  type    = map(string)
  default = { project = "cloud-native-ref", owner = "Smana" }
}
