output "registry" {
  description = "Equals the cluster variable model_registry on aws-0; ai-native-ref's repository variable AWS_MODEL_REGISTRY"
  value       = local.registry
}

output "push_role_arn" {
  description = "ai-native-ref's repository variable AWS_MODEL_PUSH_ROLE_ARN"
  value       = aws_iam_role.push.arn
}
