output "site_url" {
  value = local.site_url
}

output "load_balancer_dns" {
  description = "Point the domain's record (an alias in Route 53, or a CNAME) here."
  value       = aws_lb.main.dns_name
}

output "ecr_repositories" {
  value = { for k, r in aws_ecr_repository.repo : k => r.repository_url }
}

output "github_deploy_role_arn" {
  description = "Set as the AWS_DEPLOY_ROLE_ARN variable of the GitHub environment of the same name."
  value       = aws_iam_role.deploy.arn
}

output "ecs_cluster" {
  value = aws_ecs_cluster.main.name
}

output "database_endpoint" {
  value = aws_db_instance.main.address
}

output "efs_id" {
  description = "Workspace file system; the Render disk is copied here at cutover (README.md)."
  value       = aws_efs_file_system.artifacts.id
}
