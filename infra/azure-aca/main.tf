# CodingICT on Azure Container Apps.
#   web  : public, Next.js with Google/Microsoft sign-in, proxies to the API
#   api  : internal only (no public address), FastAPI + models
#   state: PostgreSQL Flexible Server for encounters, audit log and approvals; Azure Files for models and flows
# One API replica on purpose: it holds training jobs and the paused-review state machine.

locals {
  api_name = "${var.name}-api"
  web_name = "${var.name}-web"
  site_url = var.custom_domain_url != "" ? var.custom_domain_url : "https://${local.web_name}.${azurerm_container_app_environment.env.default_domain}"

  api_image = "${azurerm_container_registry.acr.login_server}/codingict-api:${var.image_tag}"
  web_image = "${azurerm_container_registry.acr.login_server}/codingict-web:${var.image_tag}"

  database_url = var.use_postgres ? "postgresql://${azurerm_postgresql_flexible_server.pg[0].administrator_login}:${random_password.pg[0].result}@${azurerm_postgresql_flexible_server.pg[0].fqdn}:5432/codingict?sslmode=require" : ""

  api_secrets = { for k, v in {
    "backend-token"      = random_password.backend_token.result
    "database-url"       = local.database_url
    "openrouter-api-key" = var.openrouter_api_key
  } : k => v if v != "" }

  web_secrets = { for k, v in {
    "backend-token"         = random_password.backend_token.result
    "auth-secret"           = random_password.auth_secret.result
    "auth-google-secret"    = var.auth_google_secret
    "auth-microsoft-secret" = var.auth_microsoft_secret
  } : k => v if v != "" }

  api_env_plain = { for k, v in {
    PORT                      = "8000"
    CODINGICT_ARTIFACTS       = "/app/artifacts"
    CODINGICT_DB_SCHEMA       = "codingict"
    ADMIN_EMAILS              = var.admin_emails
    APPROVED_EMAILS           = var.approved_emails
    APPROVED_DOMAINS          = var.approved_domains
    CODINGICT_LLM_PROVIDER    = var.llm_provider
    OPENROUTER_MODEL          = var.openrouter_model
    CODINGICT_AUTOLEARN_EVERY = tostring(var.autolearn_every)
    MULTI_TENANT              = var.multi_tenant ? "1" : ""
  } : k => v if v != "" }
  api_env_secret = { for k, v in {
    BACKEND_TOKEN      = "backend-token"
    DATABASE_URL       = "database-url"
    OPENROUTER_API_KEY = "openrouter-api-key"
  } : k => v if contains(keys(local.api_secrets), v) }

  web_env_plain = { for k, v in {
    PORT                       = "3000"
    AUTH_TRUST_HOST            = "true"
    AUTH_URL                   = local.site_url
    CODINGICT_API_URL          = "http://${local.api_name}"
    AUTH_GOOGLE_ID             = var.auth_google_id
    AUTH_MICROSOFT_ENTRA_ID_ID = var.auth_microsoft_id
  } : k => v if v != "" }
  web_env_secret = { for k, v in {
    BACKEND_TOKEN                  = "backend-token"
    AUTH_SECRET                    = "auth-secret"
    AUTH_GOOGLE_SECRET             = "auth-google-secret"
    AUTH_MICROSOFT_ENTRA_ID_SECRET = "auth-microsoft-secret"
  } : k => v if contains(keys(local.web_secrets), v) }
}

resource "azurerm_resource_group" "rg" {
  name     = "rg-${var.name}"
  location = var.location
}

resource "random_password" "backend_token" {
  length  = 48
  special = false
}

resource "random_password" "auth_secret" {
  length  = 48
  special = false
}

resource "azurerm_log_analytics_workspace" "logs" {
  name                = "log-${var.name}"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
}

resource "azurerm_container_registry" "acr" {
  name                = "${var.name}acr${substr(md5(azurerm_resource_group.rg.id), 0, 6)}"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
  sku                 = "Basic"
  admin_enabled       = false
}

resource "azurerm_user_assigned_identity" "apps" {
  name                = "id-${var.name}"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
}

resource "azurerm_role_assignment" "acr_pull" {
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.apps.principal_id
}

resource "azurerm_container_app_environment" "env" {
  name                       = "cae-${var.name}"
  location                   = azurerm_resource_group.rg.location
  resource_group_name        = azurerm_resource_group.rg.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.logs.id
}

# --- models, flows, feedback and training jobs (not the database) --------------------------------------------
resource "azurerm_storage_account" "files" {
  name                            = "${var.name}st${substr(md5(azurerm_resource_group.rg.id), 0, 8)}"
  resource_group_name             = azurerm_resource_group.rg.name
  location                        = azurerm_resource_group.rg.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
}

resource "azurerm_storage_share" "artifacts" {
  name               = "artifacts"
  storage_account_id = azurerm_storage_account.files.id
  quota              = 50
}

resource "azurerm_container_app_environment_storage" "artifacts" {
  name                         = "artifacts"
  container_app_environment_id = azurerm_container_app_environment.env.id
  account_name                 = azurerm_storage_account.files.name
  share_name                   = azurerm_storage_share.artifacts.name
  access_key                   = azurerm_storage_account.files.primary_access_key
  access_mode                  = "ReadWrite"
}

# --- PostgreSQL ----------------------------------------------------------------------------------------------
resource "random_password" "pg" {
  count   = var.use_postgres ? 1 : 0
  length  = 32
  special = false
}

resource "azurerm_postgresql_flexible_server" "pg" {
  count                         = var.use_postgres ? 1 : 0
  name                          = "pg-${var.name}-${substr(md5(azurerm_resource_group.rg.id), 0, 6)}"
  resource_group_name           = azurerm_resource_group.rg.name
  location                      = azurerm_resource_group.rg.location
  version                       = "16"
  administrator_login           = "codingict"
  administrator_password        = random_password.pg[0].result
  sku_name                      = var.postgres_sku
  storage_mb                    = 32768
  backup_retention_days         = 7
  public_network_access_enabled = true
  zone                          = "1"
  lifecycle {
    ignore_changes = [zone]
  }
}

resource "azurerm_postgresql_flexible_server_database" "db" {
  count     = var.use_postgres ? 1 : 0
  name      = "codingict"
  server_id = azurerm_postgresql_flexible_server.pg[0].id
  collation = "en_US.utf8"
  charset   = "UTF8"
}

# 0.0.0.0 means "Azure services": the only network that can reach the database, and still needs the password and TLS.
# For a private-only database use a VNet-integrated environment and a delegated subnet instead.
resource "azurerm_postgresql_flexible_server_firewall_rule" "azure" {
  count            = var.use_postgres ? 1 : 0
  name             = "allow-azure-services"
  server_id        = azurerm_postgresql_flexible_server.pg[0].id
  start_ip_address = "0.0.0.0"
  end_ip_address   = "0.0.0.0"
}

# --- API (internal) ------------------------------------------------------------------------------------------
resource "azurerm_container_app" "api" {
  name                         = local.api_name
  container_app_environment_id = azurerm_container_app_environment.env.id
  resource_group_name          = azurerm_resource_group.rg.name
  revision_mode                = "Single"

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.apps.id]
  }
  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.apps.id
  }

  dynamic "secret" {
    for_each = nonsensitive(toset(keys(local.api_secrets)))
    content {
      name  = secret.value
      value = local.api_secrets[secret.value]
    }
  }

  ingress {
    external_enabled = false
    target_port      = 8000
    transport        = "http"
    traffic_weight {
      percentage      = 100
      latest_revision = true
    }
  }

  template {
    min_replicas = 1
    max_replicas = 1
    volume {
      name         = "artifacts"
      storage_type = "AzureFile"
      storage_name = azurerm_container_app_environment_storage.artifacts.name
    }
    container {
      name   = "api"
      image  = local.api_image
      cpu    = var.api_cpu
      memory = var.api_memory
      volume_mounts {
        name = "artifacts"
        path = "/app/artifacts"
      }
      dynamic "env" {
        for_each = local.api_env_plain
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = nonsensitive(local.api_env_secret)
        content {
          name        = env.key
          secret_name = env.value
        }
      }
      startup_probe {
        transport               = "HTTP"
        port                    = 8000
        path                    = "/health"
        initial_delay           = 10
        interval_seconds        = 10
        failure_count_threshold = 30
      }
      liveness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/health"
      }
    }
  }

  depends_on = [azurerm_role_assignment.acr_pull, azurerm_postgresql_flexible_server_database.db]
}

# --- Web (public) --------------------------------------------------------------------------------------------
resource "azurerm_container_app" "web" {
  name                         = local.web_name
  container_app_environment_id = azurerm_container_app_environment.env.id
  resource_group_name          = azurerm_resource_group.rg.name
  revision_mode                = "Single"

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.apps.id]
  }
  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.apps.id
  }

  dynamic "secret" {
    for_each = nonsensitive(toset(keys(local.web_secrets)))
    content {
      name  = secret.value
      value = local.web_secrets[secret.value]
    }
  }

  ingress {
    external_enabled = true
    target_port      = 3000
    transport        = "auto"
    traffic_weight {
      percentage      = 100
      latest_revision = true
    }
  }

  template {
    min_replicas = 1
    max_replicas = 3
    container {
      name   = "web"
      image  = local.web_image
      cpu    = 0.5
      memory = "1Gi"
      dynamic "env" {
        for_each = local.web_env_plain
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = nonsensitive(local.web_env_secret)
        content {
          name        = env.key
          secret_name = env.value
        }
      }
      liveness_probe {
        transport = "HTTP"
        port      = 3000
        path      = "/welcome"
      }
    }
  }

  depends_on = [azurerm_role_assignment.acr_pull, azurerm_container_app.api]
}
