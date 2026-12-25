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

variable "labels" {
  type    = map(string)
  default = { project = "cloud-native-ref", owner = "smana" }
}
