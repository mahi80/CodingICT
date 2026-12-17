output "site_url" {
  value       = local.site_url
  description = "Public address. Add <site_url>/api/auth/callback/google and /microsoft-entra-id as redirect URIs."
}

output "acr_login_server" {
  value = azurerm_container_registry.acr.login_server
}

output "acr_name" {
  value = azurerm_container_registry.acr.name
}

output "resource_group" {
  value = azurerm_resource_group.rg.name
}

output "api_internal_url" {
  value = "http://${local.api_name}"
}
