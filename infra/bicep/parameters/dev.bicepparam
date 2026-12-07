// Parameters for the dev environment (resource group rg-afc-dev).
// These names match the resources already running in dev, so a deploy adopts them
// instead of creating new ones. No secrets live in this file.
using '../main.bicep'

param environmentName = 'dev'
param location = 'eastus2'
// Scale to zero when idle: near-free, but the first request after a quiet
// period takes ~10-30 seconds while the app starts.
param minReplicas = 0
param maxReplicas = 2

// Set by the deploy workflow to the git commit SHA.
param imageTag = readEnvironmentVariable('IMAGE_TAG', 'latest')

// Existing shared resources
param acrName = 'acrafcdmalone'
param acrResourceGroup = 'rg-afc-shared'
param foundryAccountName = 'dmalone132-2109-resource'
param foundryResourceGroup = 'rg-dmalone132-2100'
param foundryProjectEndpoint = 'https://dmalone132-2109-resource.services.ai.azure.com/api/projects/dmalone132-2109'
param foundryAgentModel = 'gpt-4o'

// Azure AI Search: East US 2 had no capacity, so Search lives in East US.
// Free tier: $0, 50 MB, one per subscription. Switch to 'basic' (~$74/month) if you outgrow it.
param searchServiceName = 'srch-afc-dev-26844'
param searchLocation = 'eastus'
param searchSku = 'free'

// Lakehouse storage (ADLS Gen2)
param storageAccountName = 'stafcdev16257'

// Microsoft Entra sign-in: the app registration's Application (client) ID.
// Its client secret must be in this environment's Key Vault as 'easy-auth-client-secret'.
// Leave empty ('') only if you want the app open without sign-in.
param authClientId = '<auth-app-client-id>'
