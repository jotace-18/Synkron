resource "azurerm_role_assignment" "github_actions_reader" {
  scope                            = azurerm_resource_group.lab.id
  role_definition_name             = "Reader"
  principal_id                     = var.github_actions_principal_id
  principal_type                   = "ServicePrincipal"
  skip_service_principal_aad_check = true
}

resource "azurerm_role_definition" "github_actions_deploy" {
  name        = "Synkron Deploy ${var.resource_group_name}"
  scope       = azurerm_resource_group.lab.id
  description = "Ejecutar scripts de despliegue en la VM de Synkron."

  permissions {
    actions = [
      "Microsoft.Compute/virtualMachines/runCommand/action"
    ]
  }

  assignable_scopes = [
    azurerm_resource_group.lab.id
  ]
}

resource "azurerm_role_assignment" "github_actions_deploy" {
  scope                            = module.compute.virtual_machine_id
  role_definition_id               = azurerm_role_definition.github_actions_deploy.role_definition_resource_id
  principal_id                     = var.github_actions_principal_id
  principal_type                   = "ServicePrincipal"
  skip_service_principal_aad_check = true
}
