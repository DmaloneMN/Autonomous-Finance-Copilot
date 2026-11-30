// Grants the app's identity the Azure AI User role (also called Foundry User) on an
// existing Foundry resource. That role lets it create agent versions and run
// agents in the resource's projects. Deployed as a module so the Foundry resource
// can live in a different resource group from the app.

@description('Name of the existing Foundry resource (Microsoft.CognitiveServices account).')
param foundryAccountName string

@description('Principal (object) ID of the app identity.')
param principalId string

var azureAiUserRoleId = '53ca6127-db72-4b80-b1b0-d745d6d5456d'

resource foundry 'Microsoft.CognitiveServices/accounts@2024-10-01' existing = {
  name: foundryAccountName
}

resource azureAiUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(foundry.id, principalId, azureAiUserRoleId)
  scope: foundry
  properties: {
    principalId: principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', azureAiUserRoleId)
  }
}
