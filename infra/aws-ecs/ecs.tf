# The two services on ECS Fargate. The API runs as ONE task on purpose, as on Render: it holds training jobs and the
# paused-review state machine, and its background loops (assurance, drift, ladder timer, outbox, alerts) must not run
# twice. The web service scales; it reaches the API by its private name (Cloud Map), never through the load balancer.

locals {
  log_days  = coalesce(var.log_retention_days, local.production ? 365 : 30)
  web_count = coalesce(var.web_count, local.production ? 2 : 1)
  site_url  = var.public_url != "" ? var.public_url : "${var.certificate_arn != "" ? "https" : "http"}://${aws_lb.main.dns_name}"
  api_host  = "api.${aws_service_discovery_private_dns_namespace.main.name}"

  api_env = merge({
    PORT                     = "8000"
    CODINGICT_ARTIFACTS      = "/app/artifacts"
    CODINGICT_DB_SCHEMA      = "codingict"
    CODINGICT_LLM_PROVIDER   = var.llm_provider
    BEDROCK_MODEL_ID         = var.bedrock_model_id
    CODINGICT_LLM_DEIDENTIFY = "on"
    CODINGICT_OCR_LLM        = var.ocr_vision_model_id != "" ? "bedrock" : "off"
    OCR_LLM_MODEL            = var.ocr_vision_model_id
  }, var.api_settings)

  web_env = merge({
    PORT              = "3000"
    AUTH_TRUST_HOST   = "true"
    AUTH_URL          = local.site_url
    CODINGICT_API_URL = "http://${local.api_host}:8000"
  }, var.web_settings)
}

# ---------------------------------------------------------------- images
resource "aws_ecr_repository" "repo" {
  for_each             = toset(["api", "web"])
  name                 = "${var.name}-${var.environment}-${each.key}"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = !local.production
  image_scanning_configuration {
    scan_on_push = true
  }
  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = aws_kms_key.main.arn
  }
}

resource "aws_ecr_lifecycle_policy" "repo" {
  for_each   = aws_ecr_repository.repo
  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the last 30 images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 30 }
      action       = { type = "expire" }
    }]
  })
}

# ---------------------------------------------------------------- cluster, logs, names
resource "aws_ecs_cluster" "main" {
  name = "${var.name}-${var.environment}"
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_cloudwatch_log_group" "svc" {
  for_each          = toset(["api", "web"])
  name              = "/${var.name}/${var.environment}/${each.key}"
  retention_in_days = local.log_days
  kms_key_id        = aws_kms_key.main.arn
}

resource "aws_service_discovery_private_dns_namespace" "main" {
  name = "${var.environment}.${var.name}.internal"
  vpc  = aws_vpc.main.id
}

resource "aws_service_discovery_service" "api" {
  name = "api"
  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.main.id
    dns_records {
      type = "A"
      ttl  = 10
    }
    routing_policy = "MULTIVALUE"
  }
}

# ---------------------------------------------------------------- roles
data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
  }
}

# Used by ECS itself to pull images, write logs and read the secrets at start.
resource "aws_iam_role" "execution" {
  name_prefix        = "${var.name}-exec-"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:${data.aws_partition.p.partition}:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "execution_secrets" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = local.all_secret_arns },
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = aws_kms_key.main.arn }
    ]
  })
}

# The API's own identity: Bedrock in this region, and its file system. Nothing else.
resource "aws_iam_role" "api_task" {
  name_prefix        = "${var.name}-api-"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "api_task" {
  role = aws_iam_role.api_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "Bedrock"
        Effect = "Allow"
        Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
        Resource = [
          "arn:${data.aws_partition.p.partition}:bedrock:${var.region}::foundation-model/*",
          "arn:${data.aws_partition.p.partition}:bedrock:${var.region}:${local.account}:inference-profile/*"
        ]
      },
      {
        Sid      = "Workspace"
        Effect   = "Allow"
        Action   = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]
        Resource = aws_efs_file_system.artifacts.arn
      }
    ]
  })
}

resource "aws_iam_role" "web_task" {
  name_prefix        = "${var.name}-web-"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

# ---------------------------------------------------------------- task definitions
resource "aws_ecs_task_definition" "api" {
  family                   = "${var.name}-${var.environment}-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.api_cpu
  memory                   = var.api_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.api_task.arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  volume {
    name = "artifacts"
    efs_volume_configuration {
      file_system_id     = aws_efs_file_system.artifacts.id
      transit_encryption = "ENABLED"
      authorization_config {
        access_point_id = aws_efs_access_point.artifacts.id
        iam             = "ENABLED"
      }
    }
  }
  container_definitions = jsonencode([{
    name         = "api"
    image        = "${aws_ecr_repository.repo["api"].repository_url}:${var.image_tag}"
    essential    = true
    portMappings = [{ containerPort = 8000, protocol = "tcp" }]
    environment  = [for k in sort(keys(local.api_env)) : { name = k, value = local.api_env[k] } if local.api_env[k] != ""]
    secrets      = local.api_secret_refs
    mountPoints  = [{ sourceVolume = "artifacts", containerPath = "/app/artifacts", readOnly = false }]
    healthCheck = {
      command     = ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5)\""]
      interval    = 30
      timeout     = 10
      retries     = 3
      startPeriod = 300
    }
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.svc["api"].name
        awslogs-region        = var.region
        awslogs-stream-prefix = "api"
      }
    }
  }])
  lifecycle {
    precondition {
      condition     = !(local.production && var.llm_provider == "openrouter")
      error_message = "OpenRouter is for synthetic data only: production uses bedrock (or ollama, or none)."
    }
    precondition {
      condition     = var.llm_provider != "bedrock" || var.bedrock_model_id != ""
      error_message = "llm_provider = bedrock needs bedrock_model_id."
    }
  }
}

resource "aws_ecs_task_definition" "web" {
  family                   = "${var.name}-${var.environment}-web"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.web_cpu
  memory                   = var.web_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.web_task.arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name         = "web"
    image        = "${aws_ecr_repository.repo["web"].repository_url}:${var.image_tag}"
    essential    = true
    portMappings = [{ containerPort = 3000, protocol = "tcp" }]
    environment  = [for k in sort(keys(local.web_env)) : { name = k, value = local.web_env[k] } if local.web_env[k] != ""]
    secrets      = local.web_secret_refs
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.svc["web"].name
        awslogs-region        = var.region
        awslogs-stream-prefix = "web"
      }
    }
  }])
}

# ---------------------------------------------------------------- services
resource "aws_ecs_service" "api" {
  name            = "api"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.api.arn
  desired_count   = 1
  launch_type     = "FARGATE"
  # Stop the old task before the new one starts: two copies would run the background loops twice.
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.api.id]
    assign_public_ip = false
  }
  service_registries {
    registry_arn = aws_service_discovery_service.api.arn
  }
  depends_on = [aws_efs_mount_target.artifacts]
  lifecycle {
    ignore_changes = [task_definition] # later images come from the deploy workflow
  }
}

resource "aws_ecs_service" "web" {
  name                               = "web"
  cluster                            = aws_ecs_cluster.main.id
  task_definition                    = aws_ecs_task_definition.web.arn
  desired_count                      = local.web_count
  launch_type                        = "FARGATE"
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  health_check_grace_period_seconds  = 60
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.web.id]
    assign_public_ip = false
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.web.arn
    container_name   = "web"
    container_port   = 3000
  }
  depends_on = [aws_lb_listener.https, aws_lb_listener.http]
  lifecycle {
    ignore_changes = [task_definition]
  }
}
