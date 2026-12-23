variable "environment" {
  description = "staging or production. Production turns on Multi-AZ, deletion protection and HTTPS-only."
  type        = string
  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment is staging or production."
  }
}

variable "region" {
  description = "AWS region, e.g. ap-south-1 (Mumbai)."
  type        = string
  default     = "ap-south-1"
}

variable "name" {
  description = "Prefix for resource names."
  type        = string
  default     = "codingict"
}

variable "github_repo" {
  description = "owner/repo allowed to deploy through GitHub OIDC."
  type        = string
  default     = "mahi80/CodingICT"
}

variable "image_tag" {
  description = "Image tag deployed by Terraform. Later deploys come from the GitHub workflow (deploy-aws.yml)."
  type        = string
  default     = "bootstrap"
}

# ---------------------------------------------------------------- network
variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "nat_per_az" {
  description = "One NAT gateway per Availability Zone (production) instead of one shared (staging)."
  type        = bool
  default     = null
}

variable "certificate_arn" {
  description = "ACM certificate for the public domain. Empty = plain HTTP, allowed for staging only."
  type        = string
  default     = ""
}

variable "public_url" {
  description = "The address people use, e.g. https://app.example.com. Empty = the load balancer's own name."
  type        = string
  default     = ""
}

# ---------------------------------------------------------------- sizes
variable "api_cpu" {
  type    = number
  default = 2048
}

variable "api_memory" {
  description = "MiB. 4096: PyTorch, the models, OCR and the name finder are loaded together."
  type        = number
  default     = 4096
}

variable "web_cpu" {
  type    = number
  default = 512
}

variable "web_memory" {
  type    = number
  default = 1024
}

variable "web_count" {
  type    = number
  default = null
}

variable "db_instance_class" {
  type    = string
  default = null
}

variable "db_storage_gb" {
  type    = number
  default = null
}

variable "postgres_version" {
  description = "Major version; CI tests 16 and 18."
  type        = string
  default     = "16"
}

variable "log_retention_days" {
  type    = number
  default = null
}

# ---------------------------------------------------------------- app settings (plain, not secret)
variable "llm_provider" {
  description = "bedrock in production; openrouter is for synthetic data only and is refused in production."
  type        = string
  default     = "bedrock"
  validation {
    condition     = contains(["bedrock", "openrouter", "ollama", "none"], var.llm_provider)
    error_message = "llm_provider is bedrock, openrouter, ollama or none."
  }
}

variable "bedrock_model_id" {
  description = "A model or inference-profile id enabled in this account and region."
  type        = string
  default     = ""
}

variable "ocr_vision_model_id" {
  description = "A vision-capable Bedrock model or inference profile for handwriting and hard scans. Empty = off."
  type        = string
  default     = ""
}

variable "api_settings" {
  description = "Other plain settings for the API, e.g. CODINGICT_ASSURANCE_SECONDS, CODINGICT_LADDER_HOURS, ADMINS_CAN_CODE."
  type        = map(string)
  default     = {}
}

variable "web_settings" {
  description = "Other plain settings for the web service, e.g. AUTH_GOOGLE_ID, AUTH_MICROSOFT_ENTRA_ID_ID, UPLOAD_WAIT_MINUTES."
  type        = map(string)
  default     = {}
}

# ---------------------------------------------------------------- secrets
# Pass these as TF_VAR_api_secret_values / TF_VAR_web_secret_values or in a *.tfvars file that is NOT committed.
# Each key becomes a Secrets Manager secret and an environment variable of that name in the task.
# BACKEND_TOKEN, AUTH_SECRET and DATABASE_URL are generated here and need not be passed.
variable "api_secret_values" {
  description = "e.g. ADMIN_EMAILS, APPROVED_EMAILS, OUTBOX_SIGNING_SECRET, BILLING_WEBHOOK_URL, SMTP_PASSWORD, EHR_FHIR_TOKEN."
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "web_secret_values" {
  description = "e.g. AUTH_GOOGLE_SECRET, AUTH_MICROSOFT_ENTRA_ID_SECRET."
  type        = map(string)
  default     = {}
  sensitive   = true
}

# ---------------------------------------------------------------- owner
variable "alert_email" {
  description = "Receives alarms and the budget notice. The subscription must be confirmed from the email."
  type        = string
}

variable "monthly_budget_usd" {
  description = "A budget notice is sent at 80% of this, forecast and actual."
  type        = number
}

variable "enable_account_guards" {
  description = "GuardDuty, Security Hub and a CloudTrail trail for this account. Turn off only where the organisation already runs them."
  type        = bool
  default     = true
}
