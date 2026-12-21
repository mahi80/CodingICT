# PostgreSQL on RDS for encounters, the audit log, approvals and the desks; an encrypted EFS file system for the
# workspace folder the app keeps today on Render's disk (models, flows, feedback, uploads). EFS keeps the app's file
# layout as it is, so the move needs no storage code; backups of both go through AWS Backup.

locals {
  db_class   = coalesce(var.db_instance_class, local.production ? "db.m7g.large" : "db.t4g.medium")
  db_storage = coalesce(var.db_storage_gb, local.production ? 100 : 50)
}

resource "aws_db_subnet_group" "main" {
  name_prefix = "${var.name}-"
  subnet_ids  = aws_subnet.isolated[*].id
}

resource "aws_db_parameter_group" "main" {
  name_prefix = "${var.name}-pg${var.postgres_version}-"
  family      = "postgres${var.postgres_version}"
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
  parameter {
    name  = "log_min_duration_statement"
    value = "2000"
  }
  lifecycle {
    create_before_destroy = true
  }
}

resource "random_password" "db" {
  length  = 40
  special = false
}

resource "aws_db_instance" "main" {
  identifier_prefix                     = "${var.name}-${var.environment}-"
  engine                                = "postgres"
  engine_version                        = var.postgres_version
  instance_class                        = local.db_class
  allocated_storage                     = local.db_storage
  max_allocated_storage                 = local.db_storage * 4
  storage_type                          = "gp3"
  storage_encrypted                     = true
  kms_key_id                            = aws_kms_key.main.arn
  db_name                               = "codingict"
  username                              = "codingict"
  password                              = random_password.db.result
  db_subnet_group_name                  = aws_db_subnet_group.main.name
  parameter_group_name                  = aws_db_parameter_group.main.name
  vpc_security_group_ids                = [aws_security_group.db.id]
  publicly_accessible                   = false
  multi_az                              = local.production
  backup_retention_period               = 35
  backup_window                         = "20:30-21:30" # 02:00-03:00 IST
  maintenance_window                    = "sun:21:30-sun:22:30"
  copy_tags_to_snapshot                 = true
  deletion_protection                   = local.production
  skip_final_snapshot                   = !local.production
  final_snapshot_identifier             = local.production ? "${var.name}-${var.environment}-final" : null
  performance_insights_enabled          = true
  performance_insights_kms_key_id       = aws_kms_key.main.arn
  performance_insights_retention_period = 7
  enabled_cloudwatch_logs_exports       = ["postgresql"]
  auto_minor_version_upgrade            = true
}

# ---------------------------------------------------------------- workspace files
resource "aws_efs_file_system" "artifacts" {
  encrypted        = true
  kms_key_id       = aws_kms_key.main.arn
  performance_mode = "generalPurpose"
  throughput_mode  = "elastic"
  lifecycle_policy {
    transition_to_ia = "AFTER_90_DAYS"
  }
  tags = { Name = "${var.name}-${var.environment}-artifacts" }
}

resource "aws_efs_mount_target" "artifacts" {
  count           = 2
  file_system_id  = aws_efs_file_system.artifacts.id
  subnet_id       = aws_subnet.private[count.index].id
  security_groups = [aws_security_group.efs.id]
}

resource "aws_efs_access_point" "artifacts" {
  file_system_id = aws_efs_file_system.artifacts.id
  posix_user {
    uid = 0
    gid = 0
  }
  root_directory {
    path = "/artifacts"
    creation_info {
      owner_uid   = 0
      owner_gid   = 0
      permissions = "750"
    }
  }
}

resource "aws_efs_file_system_policy" "artifacts" {
  file_system_id = aws_efs_file_system.artifacts.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "TlsOnly"
        Effect    = "Deny"
        Principal = { AWS = "*" }
        Action    = "*"
        Resource  = aws_efs_file_system.artifacts.arn
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Sid       = "ApiTask"
        Effect    = "Allow"
        Principal = { AWS = aws_iam_role.api_task.arn }
        Action    = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]
        Resource  = aws_efs_file_system.artifacts.arn
        Condition = { StringEquals = { "elasticfilesystem:AccessPointArn" = aws_efs_access_point.artifacts.arn } }
      }
    ]
  })
}

# ---------------------------------------------------------------- backups (R-1, D-3)
resource "aws_backup_vault" "main" {
  name        = "${var.name}-${var.environment}"
  kms_key_arn = aws_kms_key.main.arn
}

resource "aws_backup_plan" "main" {
  name = "${var.name}-${var.environment}"
  rule {
    rule_name         = "daily"
    target_vault_name = aws_backup_vault.main.name
    schedule          = "cron(0 21 * * ? *)" # 02:30 IST
    lifecycle {
      delete_after = 35
    }
  }
}

data "aws_iam_policy_document" "backup_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["backup.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "backup" {
  name_prefix        = "${var.name}-backup-"
  assume_role_policy = data.aws_iam_policy_document.backup_assume.json
}

resource "aws_iam_role_policy_attachment" "backup" {
  role       = aws_iam_role.backup.name
  policy_arn = "arn:${data.aws_partition.p.partition}:iam::aws:policy/service-role/AWSBackupServiceRolePolicyForBackup"
}

resource "aws_backup_selection" "main" {
  name         = "${var.name}-${var.environment}"
  plan_id      = aws_backup_plan.main.id
  iam_role_arn = aws_iam_role.backup.arn
  resources    = [aws_db_instance.main.arn, aws_efs_file_system.artifacts.arn]
}
