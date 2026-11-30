// Parameters for the staging environment (resource group rg-afc-staging).
// Replace the <placeholders> with your values. Secrets are read from
// environment variables at deploy time, never stored in this file.
using '../main.bicep'

param environmentName = 'staging'
param minReplicas = 2
param maxReplicas = 4
param searchSku = 'basic'

// Set by the deploy workflow to the git commit SHA.
param imageTag = readEnvironmentVariable('IMAGE_TAG', 'latest')

// Existing shared resources
param acrName = '<your-acr-name>'
param acrResourceGroup = '<acr-resource-group>'
param foundryAccountName = '<your-foundry-resource-name>'
param foundryResourceGroup = '<foundry-resource-group>'
param foundryProjectEndpoint = 'https://<your-foundry-resource-name>.services.ai.azure.com/api/projects/<project>'
param foundryAgentModel = 'gpt-4o'

// Microsoft Fabric
param fabricWorkspaceId = '<fabric-workspace-id>'
param fabricLakehouseId = '<fabric-lakehouse-id>'
param adlsConnectionString = readEnvironmentVariable('ADLS_CONNECTION_STRING', '')
