// Autonomous Finance Copilot: application infrastructure for one environment.
//
// Creates (or adopts, when the names already exist):
//   user-assigned identity, Log Analytics, Container Apps environment and app,
//   Azure AI Search (identity-only access), ADLS Gen2 lakehouse storage (identity-only),
//   Key Vault (holds the sign-in client secret), Microsoft Entra sign-in for the app.
// Expects to already exist: Azure Container Registry, Microsoft Foundry resource + project
//   with a model deployment, and (for sign-in) an Entra app registration whose client secret
//   is stored in the Key Vault. See docs/DEPLOYMENT.md.
//
// No keys or connection strings: the app signs in to Foundry, Search, storage, Key Vault and
// the registry with its managed identity.
//
//   az deployment group create -g rg-afc-dev \
//     -f infra/bicep/main.bicep -p infra/bicep/parameters/dev.bicepparam

targetScope = 'resourceGroup'

// ── Environment ───────────────────────────────────────────────────────────────
@description('Environment name. Drives resource names and sizing.')
@allowed(['dev', 'staging', 'prod'])
param environmentName string

@description('Location for the app, storage and Key Vault.')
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

@description('Foundry project endpoint: https://<resource>.services.ai.azure.com/api/projects/<project>')
param foundryProjectEndpoint string

@description('Model deployment name in the Foundry project used by the agents.')
param foundryAgentModel string = 'gpt-4o'

// ── Azure AI Search ───────────────────────────────────────────────────────────
@description('Search service name (globally unique). Set it to adopt an existing service.')
param searchServiceName string = 'srch-afc-${environmentName}-${take(uniqueString(resourceGroup().id), 8)}'

@description('Region for Search. Can differ from the app when a region lacks Search capacity.')
param searchLocation string = location

@description('Search SKU. free: one per subscription, 50 MB. basic or standard for real load.')
@allowed(['free', 'basic', 'standard', 'standard2'])
param searchSku string = 'basic'

@description('Name of the finance knowledge index.')
param searchIndexName string = 'finance-knowledge'

// ── Lakehouse storage ─────────────────────────────────────────────────────────
@description('ADLS Gen2 storage account name (3-24 lowercase letters and digits). Set it to adopt an existing account.')
@minLength(3)
@maxLength(24)
param storageAccountName string = 'stafc${environmentName}${take(uniqueString(resourceGroup().id), 8)}'

@description('Container holding the Bronze/Silver/Gold tables and run history.')
param lakeContainer string = 'finance-lakehouse'

// ── Sign-in (Microsoft Entra ID) ──────────────────────────────────────────────
@description('Client ID of the Entra app registration for sign-in. Empty turns sign-in off.')
param authClientId string = ''

@description('Tenant whose users may sign in.')
param authTenantId string = tenant().tenantId

@description('Key Vault secret holding the sign-in app registration client secret.')
param authSecretName string = 'easy-auth-client-secret'

// ── Names ─────────────────────────────────────────────────────────────────────
var suffix = take(uniqueString(resourceGroup().id), 8)
var names = {
  identity: 'id-afc-${environmentName}'
  logAnalytics: 'log-afc-${environmentName}'
  containerEnv: 'cae-afc-${environmentName}'
  containerApp: 'ca-afc-${environmentName}'
  keyVault: 'kvafc${environmentName}${suffix}' // globally unique, max 24 chars
}
var tags = {
  project: 'autonomous-finance-copilot'
  environment: environmentName
}
var authEnabled = !empty(authClientId)
// Must match the secret name the app's sign-in settings refer to.
var authSecretRef = 'microsoft-provider-authentication-secret'

// Built-in role definition IDs
var roles = {
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  searchIndexDataReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
  storageBlobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
}

// ── Identity used by the app ──────────────────────────────────────────────────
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

// ── Azure AI Search (Entra ID access only for the app) ────────────────────────
resource aiSearch 'Microsoft.Search/searchServices@2023-11-01' = {
  name: searchServiceName
  location: searchLocation
  tags: tags
  sku: {
    name: searchSku
  }
  properties: {
    replicaCount: 1
    partitionCount: 1
    hostingMode: 'default'
    authOptions: {
      aadOrApiKey: {
        aadAuthFailureMode: 'http401WithBearerChallenge'
      }
    }
  }
}

resource searchReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(aiSearch.id, appIdentity.id, roles.searchIndexDataReader)
  scope: aiSearch
  properties: {
    principalId: appIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.searchIndexDataReader)
  }
}

// ── Lakehouse storage (ADLS Gen2, no shared keys) ─────────────────────────────
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageAccountName
  location: location
  tags: tags
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
  properties: {
    isHnsEnabled: true
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource lake 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: lakeContainer
}

// The app reads Gold tables and writes run history, in this container only.
resource lakeContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(lake.id, appIdentity.id, roles.storageBlobDataContributor)
  scope: lake
  properties: {
    principalId: appIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.storageBlobDataContributor)
  }
}

// ── Key Vault (sign-in client secret) ─────────────────────────────────────────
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

var authSecrets = authEnabled ? [
  {
    name: authSecretRef
    keyVaultUrl: '${keyVault.properties.vaultUri}secrets/${authSecretName}'
    identity: appIdentity.id
  }
] : []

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
      secrets: authSecrets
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
          env: [
            { name: 'APP_ENV', value: environmentName }
            // Tells DefaultAzureCredential which managed identity to use.
            { name: 'AZURE_CLIENT_ID', value: appIdentity.properties.clientId }
            { name: 'FOUNDRY_PROJECT_ENDPOINT', value: foundryProjectEndpoint }
            { name: 'FOUNDRY_AGENT_MODEL', value: foundryAgentModel }
            { name: 'AZURE_SEARCH_ENDPOINT', value: 'https://${aiSearch.name}.search.windows.net' }
            { name: 'AZURE_SEARCH_INDEX_FINANCE', value: searchIndexName }
            { name: 'ADLS_ACCOUNT_NAME', value: storage.name }
            { name: 'ADLS_CONTAINER', value: lakeContainer }
          ]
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
    searchReader
    lakeContributor
  ]
}

// Microsoft Entra sign-in in front of the whole app; /health stays open for probes.
resource signIn 'Microsoft.App/containerApps/authConfigs@2024-03-01' = if (authEnabled) {
  parent: containerApp
  name: 'current'
  properties: {
    platform: {
      enabled: true
    }
    globalValidation: {
      unauthenticatedClientAction: 'RedirectToLoginPage'
      redirectToProvider: 'azureactivedirectory'
      excludedPaths: ['/health']
    }
    identityProviders: {
      azureActiveDirectory: {
        enabled: true
        registration: {
          clientId: authClientId
          clientSecretSettingName: authSecretRef
          openIdIssuer: '${environment().authentication.loginEndpoint}${authTenantId}/v2.0'
        }
      }
    }
    httpSettings: {
      requireHttps: true
    }
  }
}

// ── Outputs ───────────────────────────────────────────────────────────────────
output containerAppName string = containerApp.name
output containerAppUrl string = 'https://${containerApp.properties.configuration.ingress.fqdn}'
output keyVaultName string = keyVault.name
output searchServiceName string = aiSearch.name
output searchEndpoint string = 'https://${aiSearch.name}.search.windows.net'
output storageAccountName string = storage.name
output appIdentityClientId string = appIdentity.properties.clientId
output appIdentityPrincipalId string = appIdentity.properties.principalId
output signInEnabled bool = authEnabled
