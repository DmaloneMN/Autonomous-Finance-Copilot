// Parameters for the dev environment (resource group rg-afc-dev).
// Replace the <placeholders> with your values. Secrets are read from
// environment variables at deploy time, never stored in this file.
using '../main.bicep'

param environmentName = 'dev'
param location = 'eastus2'
// Scale to zero when idle: near-free, but the first request after a quiet
// period takes ~10-30 seconds while the app starts.
param minReplicas = 0
param maxReplicas = 2
// Free tier: $0, 50 MB, one per subscription. Switch to 'basic' (~$74/month) if you outgrow it.
param searchSku = 'free'

// Set by the deploy workflow to the git commit SHA.
param imageTag = readEnvironmentVariable('IMAGE_TAG', 'latest')

// Existing shared resources
param acrName = 'acrafcdmalone'
param acrResourceGroup = 'rg-afc-shared'
param foundryAccountName = 'dmalone132-2109-resource'
param foundryResourceGroup = 'rg-dmalone132-2100'
param foundryProjectEndpoint = 'https://dmalone132-2109-resource.services.ai.azure.com/api/projects/dmalone132-2109'
param foundryAgentModel = 'gpt-4o'

// Microsoft Fabric
param fabricWorkspaceId = '71f7cf68-eb6b-497a-a1ed-28d3f9b98b7e'
param fabricLakehouseId = 'e574b13e-3480-498a-be2c-d0189a7d95e4'
param adlsConnectionString = readEnvironmentVariable('ADLS_CONNECTION_STRING', '')
