# Offline: the provider is mocked. Run: tofu init -backend=false && tofu test
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{}" }
  }
  override_data {
    target = data.aws_caller_identity.this
    values = { account_id = "111122223333" }
  }
}

variables {
  models = ["example"]
}

run "one_workflow_pushes_to_one_prefix" {
  command = plan

  assert {
    condition     = aws_ecr_repository.model["example"].name == "xplane-models/example" && aws_ecr_repository.model["example"].image_tag_mutability == "IMMUTABLE"
    error_message = "the repository must be under the prefix, with immutable tags"
  }
  assert {
    condition = one([for c in data.aws_iam_policy_document.trust.statement[0].condition : c.values
    if endswith(c.variable, ":job_workflow_ref")]) == tolist(["Smana/ai-native-ref/.github/workflows/model-weights.yaml@refs/heads/main"])
    error_message = "the role must trust the model-weights workflow on main only"
  }
  assert {
    condition     = jsondecode(aws_ecr_lifecycle_policy.model["example"].policy).rules[0].selection.tagPatternList == ["r*"]
    error_message = "the lifecycle rule must not count signatures"
  }
  assert {
    condition     = output.registry == "111122223333.dkr.ecr.eu-west-3.amazonaws.com/xplane-models"
    error_message = "registry must be what the cluster variable model_registry holds"
  }
}
