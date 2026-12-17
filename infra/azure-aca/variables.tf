variable "subscription_id" {
  type        = string
  description = "Azure subscription id."
}

variable "name" {
  type        = string
  default     = "codingict"
  description = "Prefix for every resource. Lowercase letters and digits, 3-12 characters (it also names the registry and storage account)."
  validation {
    condition     = can(regex("^[a-z0-9]{3,12}$", var.name))
    error_message = "Use 3-12 lowercase letters or digits."
  }
}

variable "location" {
  type        = string
  default     = "centralindia"
  description = "Azure region."
}

variable "image_tag" {
  type        = string
  default     = "latest"
  description = "Tag of the images in the registry (see deploy.sh)."
}

variable "use_postgres" {
  type        = bool
  default     = true
  description = "Keep encounters, audit log and sign-in approvals in Azure Database for PostgreSQL. Strongly recommended: SQLite on an Azure Files share is unsafe."
}

variable "postgres_sku" {
  type    = string
  default = "B_Standard_B1ms"
}

variable "custom_domain_url" {
  type        = string
  default     = ""
  description = "Public https URL of the site if you map your own domain. Leave empty to use the Container Apps default address. Sign-in redirect URIs must match it."
}

variable "api_cpu" {
  type    = number
  default = 2
}

variable "api_memory" {
  type        = string
  default     = "4Gi"
  description = "PyTorch plus models and training jobs need at least 2Gi; 4Gi is comfortable."
}

variable "admin_emails" {
  type        = string
  default     = ""
  description = "Comma separated emails that approve sign-ins."
}

variable "approved_emails" {
  type    = string
  default = ""
}

variable "approved_domains" {
  type    = string
  default = ""
}

variable "multi_tenant" {
  type    = bool
  default = false
}

variable "llm_provider" {
  type    = string
  default = "none"
  validation {
    condition     = contains(["none", "openrouter", "ollama"], var.llm_provider)
    error_message = "none, openrouter or ollama."
  }
}

variable "openrouter_model" {
  type    = string
  default = "meta-llama/llama-3.3-70b-instruct"
}

variable "autolearn_every" {
  type    = number
  default = 50
}

# Secrets: put them in a *.tfvars file that is NOT committed, or pass them as TF_VAR_ environment variables.
variable "openrouter_api_key" {
  type      = string
  default   = ""
  sensitive = true
}

variable "auth_google_id" {
  type    = string
  default = ""
}

variable "auth_google_secret" {
  type      = string
  default   = ""
  sensitive = true
}

variable "auth_microsoft_id" {
  type    = string
  default = ""
}

variable "auth_microsoft_secret" {
  type      = string
  default   = ""
  sensitive = true
}
