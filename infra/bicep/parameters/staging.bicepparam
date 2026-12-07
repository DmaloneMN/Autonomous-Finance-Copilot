// Parameters for the staging environment (resource group rg-afc-staging).
// Replace the <placeholders> before the first deploy. No secrets live in this file.
using '../main.bicep'

param environmentName = 'staging'
param location = 'eastus2'
param minReplicas = 2
param maxReplicas = 4

// Set by the deploy workflow to the git commit SHA.
param imageTag = readEnvironmentVariable('IMAGE_TAG', 'latest')

// Existing shared resources
param acrName = 'acrafcdmalone'
param acrResourceGroup = 'rg-afc-shared'
param foundryAccountName = 'dmalone132-2109-resource'
param foundryResourceGroup = 'rg-dmalone132-2100'
param foundryProjectEndpoint = 'https://dmalone132-2109-resource.services.ai.azure.com/api/projects/dmalone132-2109'
param foundryAgentModel = 'gpt-4o'

// Azure AI Search and storage get generated names in this resource group.
// Set searchLocation if this region has no Search capacity (dev uses 'eastus').
param searchSku = 'basic'

// Microsoft Entra sign-in: a separate app registration for this environment, with its
// client secret in this environment's Key Vault as 'easy-auth-client-secret'.
param authClientId = '<auth-app-client-id>'
