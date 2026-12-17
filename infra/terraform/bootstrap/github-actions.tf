resource "azurerm_user_assigned_identity" "github_actions" {
  name                = "id-synkron-github-actions"
  location            = azurerm_resource_group.tfstate.location
  resource_group_name = azurerm_resource_group.tfstate.name

  tags = {
    project   = "synkron"
    component = "github-actions"
  }
}

resource "azurerm_federated_identity_credential" "github_main" {
  name                      = "github-synkron-main"
  user_assigned_identity_id = azurerm_user_assigned_identity.github_actions.id
  audience                  = ["api://AzureADTokenExchange"]
  issuer                    = "https://token.actions.githubusercontent.com"
  subject                   = "repo:jotace-18@81511004/Synkron@1395561435:ref:refs/heads/main"
}

resource "azurerm_role_assignment" "github_actions_tfstate" {
  scope                            = azurerm_storage_container.tfstate.id
  role_definition_name             = "Storage Blob Data Contributor"
  principal_id                     = azurerm_user_assigned_identity.github_actions.principal_id
  principal_type                   = "ServicePrincipal"
  skip_service_principal_aad_check = true
}
