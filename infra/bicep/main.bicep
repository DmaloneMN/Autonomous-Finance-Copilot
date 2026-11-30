// Autonomous Finance Copilot: application infrastructure for one environment.
//
// Creates: user-assigned identity, Log Analytics, Container Apps environment,
//          Container App, Key Vault (with secrets), Azure AI Search.
// Expects to already exist: Azure Container Registry, Microsoft Foundry
//          resource + project (with a model deployment), Fabric workspace.
//
// Deploy one environment per resource group, e.g.:
//   az deployment group create -g rg-afc-dev \
//     -f infra/bicep/main.bicep -p infra/bicep/parameters/dev.bicepparam
// See docs/DEPLOYMENT.md for the full walkthrough.

targetScope = 'resourceGroup'

// ── Environment ───────────────────────────────────────────────────────────────
@description('Environment name. Drives resource names and sizing.')
@allowed(['dev', 'staging', 'prod'])
param environmentName string

@description('Location for all resources.')
param location string = resourceGroup().location

@description('Minimum Container App replicas. 0 lets the app scale to zero when idle.')
@minValue(0)
param minReplicas int = 1

@description('Maximum Container App replicas.')
@minValue(1)
param maxReplicas int = 3

// ── Container image ───────────────────────────────────────────────────────────
@description('Name of the existing Azure Container Registry (without .azurecr.io).')
param acrName string

@description('Resource group of the container registry. Defaults to this resource group.')
param acrResourceGroup string = resourceGroup().name

@description('Image tag to deploy, normally the git commit SHA.')
param imageTag string

// ── Microsoft Foundry ─────────────────────────────────────────────────────────
@description('Name of the existing Foundry resource (Microsoft.CognitiveServices account).')
param foundryAccountName string

@description('Resource group of the Foundry resource. Defaults to this resource group.')
param foundryResourceGroup string = resourceGroup().name

@description('Foundry project endpoint, e.g. https://<resource>.services.ai.azure.com/api/projects/<project>')
param foundryProjectEndpoint string

@description('Model deployment name in the Foundry project used by the agents.')
param foundryAgentModel string = 'gpt-4o'

// ── Azure AI Search ───────────────────────────────────────────────────────────
@description('Azure AI Search SKU. free (one per subscription, 50 MB) suits dev; basic or standard for real load.')
@allowed(['free', 'basic', 'standard', 'standard2'])
param searchSku string = 'basic'

@description('Name of the finance knowledge index.')
param searchIndexName string = 'finance-knowledge'

// ── Microsoft Fabric / ADLS ───────────────────────────────────────────────────
@description('Microsoft Fabric workspace ID.')
param fabricWorkspaceId string = ''

@description('Microsoft Fabric lakehouse ID.')
param fabricLakehouseId string = ''

@description('ADLS Gen2 container used for the medallion layers.')
param adlsContainer string = 'finance-lakehouse'

@description('ADLS Gen2 connection string. Stored in Key Vault; leave empty to skip.')
@secure()
param adlsConnectionString string = ''

// ── Names ─────────────────────────────────────────────────────────────────────
var suffix = take(uniqueString(resourceGroup().id), 8)
var names = {
  identity: 'id-afc-${environmentName}'
  logAnalytics: 'log-afc-${environmentName}'
  containerEnv: 'cae-afc-${environmentName}'
  containerApp: 'ca-afc-${environmentName}'
  keyVault: 'kvafc${environmentName}${suffix}' // globally unique, max 24 chars
  search: 'srch-afc-${environmentName}-${suffix}' // globally unique
}
var tags = {
  project: 'autonomous-finance-copilot'
  environment: environmentName
}
var hasAdls = !empty(adlsConnectionString)

// Built-in role definition IDs
var roles = {
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
}

// ── Identity used by the app (registry pull, Key Vault, Foundry) ─────────────
resource appIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: names.identity
  location: location
  tags: tags
}

// Granted before the Container App exists, so the first image pull succeeds.
module acrPull 'modules/acr-pull.bicep' = {
  name: 'acr-pull-${environmentName}'
  scope: resourceGroup(acrResourceGroup)
  params: {
    acrName: acrName
    principalId: appIdentity.properties.principalId
  }
}

module foundryAccess 'modules/foundry-access.bicep' = {
  name: 'foundry-access-${environmentName}'
  scope: resourceGroup(foundryResourceGroup)
  params: {
    foundryAccountName: foundryAccountName
    principalId: appIdentity.properties.principalId
  }
}

// ── Monitoring ────────────────────────────────────────────────────────────────
resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: names.logAnalytics
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

// ── Azure AI Search ───────────────────────────────────────────────────────────
resource aiSearch 'Microsoft.Search/searchServices@2023-11-01' = {
  name: names.search
  location: location
  tags: tags
  sku: {
    name: searchSku
  }
  properties: {
    replicaCount: 1
    partitionCount: 1
    hostingMode: 'default'
  }
}

// ── Key Vault and secrets ─────────────────────────────────────────────────────
resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: names.keyVault
  location: location
  tags: tags
  properties: {
    sku: {
      family: 'A'
      name: 'standard'
    }
    tenantId: subscription().tenantId
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 90
    enablePurgeProtection: environmentName == 'prod' ? true : null
  }
}

resource searchKeySecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: keyVault
  name: 'azure-search-api-key'
  properties: {
    value: aiSearch.listAdminKeys().primaryKey
  }
}

resource adlsSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (hasAdls) {
  parent: keyVault
  name: 'adls-connection-string'
  properties: {
    value: adlsConnectionString
  }
}

resource kvSecretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, appIdentity.id, roles.keyVaultSecretsUser)
  scope: keyVault
  properties: {
    principalId: appIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.keyVaultSecretsUser)
  }
}

// ── Container Apps ────────────────────────────────────────────────────────────
resource containerAppsEnv 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: names.containerEnv
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalytics.properties.customerId
        sharedKey: logAnalytics.listKeys().primarySharedKey
      }
    }
  }
}

var baseSecrets = [
  {
    name: 'azure-search-api-key'
    keyVaultUrl: searchKeySecret.properties.secretUri
    identity: appIdentity.id
  }
]
var adlsSecrets = hasAdls ? [
  {
    name: 'adls-connection-string'
    keyVaultUrl: '${keyVault.properties.vaultUri}secrets/adls-connection-string'
    identity: appIdentity.id
  }
] : []

var baseEnv = [
  { name: 'APP_ENV', value: environmentName }
  // Tells DefaultAzureCredential which managed identity to use.
  { name: 'AZURE_CLIENT_ID', value: appIdentity.properties.clientId }
  { name: 'FOUNDRY_PROJECT_ENDPOINT', value: foundryProjectEndpoint }
  { name: 'FOUNDRY_AGENT_MODEL', value: foundryAgentModel }
  { name: 'AZURE_SEARCH_ENDPOINT', value: 'https://${aiSearch.name}.search.windows.net' }
  { name: 'AZURE_SEARCH_INDEX_FINANCE', value: searchIndexName }
  { name: 'AZURE_SEARCH_API_KEY', secretRef: 'azure-search-api-key' }
  { name: 'FABRIC_WORKSPACE_ID', value: fabricWorkspaceId }
  { name: 'FABRIC_LAKEHOUSE_ID', value: fabricLakehouseId }
  { name: 'ADLS_CONTAINER', value: adlsContainer }
]
var adlsEnv = hasAdls ? [{ name: 'ADLS_CONNECTION_STRING', secretRef: 'adls-connection-string' }] : []

resource containerApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: names.containerApp
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${appIdentity.id}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerAppsEnv.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
      }
      registries: [
        {
          server: '${acrName}.azurecr.io'
          identity: appIdentity.id
        }
      ]
      secrets: concat(baseSecrets, adlsSecrets)
    }
    template: {
      containers: [
        {
          name: 'autonomous-finance-copilot'
          image: '${acrName}.azurecr.io/autonomous-finance-copilot:${imageTag}'
          resources: {
            cpu: json('1.0')
            memory: '2Gi'
          }
          env: concat(baseEnv, adlsEnv)
          probes: [
            {
              type: 'Liveness'
              httpGet: {
                path: '/health'
                port: 8000
              }
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/health'
                port: 8000
              }
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: {
        minReplicas: minReplicas
        maxReplicas: maxReplicas
      }
    }
  }
  // Role assignments must exist before the first revision starts.
  dependsOn: [
    acrPull
    foundryAccess
    kvSecretsUser
    adlsSecret
  ]
}

// ── Outputs ───────────────────────────────────────────────────────────────────
output containerAppName string = containerApp.name
output containerAppUrl string = 'https://${containerApp.properties.configuration.ingress.fqdn}'
output keyVaultName string = keyVault.name
output searchServiceName string = aiSearch.name
output appIdentityClientId string = appIdentity.properties.clientId
