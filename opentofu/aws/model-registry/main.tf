locals {
  registry = "${data.aws_caller_identity.this.account_id}.dkr.ecr.${var.region}.amazonaws.com/${var.prefix}"
  workflow = "${var.github_repository}/.github/workflows/model-weights.yaml@refs/heads/main"
}

data "aws_caller_identity" "this" {}

# Owned by opentofu/aws/openbao/lineage: an account can hold only one provider per issuer.
data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}

resource "aws_ecr_repository" "model" {
  # checkov:skip=CKV_AWS_136:AWS-managed AES256 encryption matches AVD-AWS-0033 in .trivyignore.yaml; weights are public checkpoints, not secrets.
  # checkov:skip=CKV_AWS_163:Weights images hold only safetensors and JSON files (no OS packages), matching AVD-AWS-0030 in .trivyignore.yaml.
  for_each = var.models

  name                 = "${var.prefix}/${each.key}"
  image_tag_mutability = "IMMUTABLE"
  encryption_configuration {
    encryption_type = "AES256"
  }
  lifecycle {
    prevent_destroy = true
  }
}

# Image tags start with `r`. Signatures are untagged referrers, or tagged `sha256-…`: neither
# counts towards the five.
resource "aws_ecr_lifecycle_policy" "model" {
  for_each = aws_ecr_repository.model

  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the last 5 weights images"
      selection = {
        tagStatus      = "tagged"
        tagPatternList = ["r*"]
        countType      = "imageCountMoreThan"
        countNumber    = 5
      }
      action = { type = "expire" }
    }]
  })
}

data "aws_iam_policy_document" "trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [data.aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["repo:${var.github_repository}:ref:refs/heads/main"]
    }
    # `sub` names the branch only: without this, any workflow on main could push.
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:job_workflow_ref"
      values   = [local.workflow]
    }
  }
}

data "aws_iam_policy_document" "push" {
  statement {
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    actions = [
      "ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer",
      "ecr:InitiateLayerUpload", "ecr:UploadLayerPart", "ecr:CompleteLayerUpload", "ecr:PutImage",
    ]
    resources = ["arn:aws:ecr:${var.region}:${data.aws_caller_identity.this.account_id}:repository/${var.prefix}/*"]
  }
}

resource "aws_iam_role" "push" {
  name                 = "xplane-model-weights-push"
  assume_role_policy   = data.aws_iam_policy_document.trust.json
  max_session_duration = 7200
}

resource "aws_iam_role_policy" "push" {
  name   = "push"
  role   = aws_iam_role.push.id
  policy = data.aws_iam_policy_document.push.json
}
