// Parameters for the dev environment (resource group rg-afc-dev).
// Replace the <placeholders> with your values. Secrets are read from
// environment variables at deploy time, never stored in this file.
using '../main.bicep'

param environmentName = 'dev'
// Scale to zero when idle: near-free, but the first request after a quiet
// period takes ~10-30 seconds while the app starts.
param minReplicas = 0
param maxReplicas = 2
// Free tier: $0, 50 MB, one per subscription. Switch to 'basic' (~$74/month) if you outgrow it.
param searchSku = 'free'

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
