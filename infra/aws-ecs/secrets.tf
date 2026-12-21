# Every secret lives in Secrets Manager under <name>/<environment>/<VARIABLE>, encrypted with the account key, and is
# injected into the task at start. None is in the image, the repository or the task definition.

resource "random_password" "backend_token" {
  length  = 48
  special = false
}

resource "random_password" "auth_secret" {
  length  = 48
  special = false
}

locals {
  generated_api = {
    BACKEND_TOKEN = random_password.backend_token.result
    DATABASE_URL  = "postgresql://${aws_db_instance.main.username}:${random_password.db.result}@${aws_db_instance.main.address}:5432/${aws_db_instance.main.db_name}?sslmode=require"
  }
  generated_web = {
    AUTH_SECRET = random_password.auth_secret.result
  }
  # Names only (not sensitive), so for_each can use them; the values stay sensitive.
  api_secret_names = toset(concat(keys(local.generated_api), nonsensitive(keys(var.api_secret_values))))
  web_secret_names = toset([for k in concat(["AUTH_SECRET"], nonsensitive(keys(var.web_secret_values))) : k if k != "BACKEND_TOKEN"])
}

resource "aws_secretsmanager_secret" "api" {
  for_each                = local.api_secret_names
  name                    = "${var.name}/${var.environment}/api/${each.key}"
  kms_key_id              = aws_kms_key.main.arn
  recovery_window_in_days = local.production ? 30 : 7
}

resource "aws_secretsmanager_secret_version" "api" {
  for_each      = local.api_secret_names
  secret_id     = aws_secretsmanager_secret.api[each.key].id
  secret_string = merge(var.api_secret_values, local.generated_api)[each.key]
}

# The web service reads the same BACKEND_TOKEN secret as the API; its other secrets are its own.
resource "aws_secretsmanager_secret" "web" {
  for_each                = local.web_secret_names
  name                    = "${var.name}/${var.environment}/web/${each.key}"
  kms_key_id              = aws_kms_key.main.arn
  recovery_window_in_days = local.production ? 30 : 7
}

resource "aws_secretsmanager_secret_version" "web" {
  for_each      = local.web_secret_names
  secret_id     = aws_secretsmanager_secret.web[each.key].id
  secret_string = merge(var.web_secret_values, local.generated_web)[each.key]
}

locals {
  api_secret_refs = [for k in sort(tolist(local.api_secret_names)) : { name = k, valueFrom = aws_secretsmanager_secret.api[k].arn }]
  web_secret_refs = concat(
    [{ name = "BACKEND_TOKEN", valueFrom = aws_secretsmanager_secret.api["BACKEND_TOKEN"].arn }],
    [for k in sort(tolist(local.web_secret_names)) : { name = k, valueFrom = aws_secretsmanager_secret.web[k].arn }]
  )
  all_secret_arns = concat([for s in aws_secretsmanager_secret.api : s.arn], [for s in aws_secretsmanager_secret.web : s.arn])
}
