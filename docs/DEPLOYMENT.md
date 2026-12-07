# Deployment Guide

How to run Autonomous Finance Copilot locally and deploy it to Azure. Every connection uses
Microsoft Entra ID (managed identity for the app, OIDC for GitHub Actions), so there are no
API keys, connection strings or stored passwords anywhere except one sign-in client secret,
which lives in Key Vault.

- [What gets deployed](#what-gets-deployed)
- [1. Run locally](#1-run-locally)
- [2. One-time Azure setup](#2-one-time-azure-setup)
- [3. One-time GitHub setup](#3-one-time-github-setup)
- [4. First deploy and data load](#4-first-deploy-and-data-load)
- [5. Everyday deploys](#5-everyday-deploys)
- [6. Troubleshooting](#6-troubleshooting)

## What gets deployed

![Architecture](architecture.svg)

| Created by `infra/bicep/main.bicep` (per environment) | Must already exist (shared) |
|---|---|
| User-assigned managed identity | Azure Container Registry |
| Container Apps environment and app, with Entra sign-in | Microsoft Foundry resource and project with a model deployment |
| Azure AI Search (identity access only) | Entra app registration for sign-in (step 2.5) |
| ADLS Gen2 storage account and `finance-lakehouse` container (no shared keys) | |
| Key Vault holding the sign-in client secret | |
| Log Analytics workspace | |

The app's identity gets these roles (the template assigns them):

| Role | Scope | Why |
|---|---|---|
| AcrPull | Container registry | Pull the app image |
| Foundry User (formerly Azure AI User) | Foundry resource | Create agent versions and run agents |
| Search Index Data Reader | Search service | Read the knowledge index |
| Storage Blob Data Contributor | `finance-lakehouse` container only | Read Gold tables, write run history |
| Key Vault Secrets User | Key Vault | Read the sign-in client secret |

Environments, one resource group each:

| Environment | Resource group | Replicas | Search | Deploys |
|---|---|---|---|---|
| dev | `rg-afc-dev` | 0–2 (scales to zero) | free | Automatically after CI passes on `main` |
| staging | `rg-afc-staging` | 2–4 | basic | Manually from the Actions tab |
| prod | `rg-afc-prod` | 3–6 | standard | Manually, then a reviewer approves |

Only using dev? Skip everything for staging and prod below.

---

## 1. Run locally

Prerequisites: Python 3.11+, the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli),
and access to a Foundry project (your account needs the **Foundry User** role on it).

```bash
git clone https://github.com/DmaloneMN/Autonomous-Finance-Copilot.git
cd Autonomous-Finance-Copilot
cp .env.example .env                       # set FOUNDRY_PROJECT_ENDPOINT and FOUNDRY_AGENT_MODEL
make install                               # app + dev tools, pinned by requirements.lock
python -m src.lake.loader --local .lake    # build a local lakehouse from the sample data
az login
make run-dev                               # console at http://localhost:8000/console
```

Search is optional locally: without `AZURE_SEARCH_ENDPOINT` the agents run without policy text.
Run `make lint` and `make test` before pushing; CI runs the same checks.

---

## 2. One-time Azure setup

Run in **Azure Cloud Shell** (Bash), or Git Bash on Windows after `export MSYS_NO_PATHCONV=1`
(otherwise Git Bash rewrites `/subscriptions/...` arguments into Windows paths).
You need **Owner** on the subscription.

### 2.1 Turn on the Azure services used

New subscriptions often have these off. Azure reports a missing one with a misleading
`SubscriptionNotFound` error.

```bash
for p in Microsoft.App Microsoft.ContainerRegistry Microsoft.OperationalInsights \
         Microsoft.Search Microsoft.KeyVault Microsoft.CognitiveServices \
         Microsoft.ManagedIdentity Microsoft.Storage; do
  az provider register --namespace $p --wait
done
```

### 2.2 Resource groups and registry

```bash
LOCATION=eastus2
ACR_NAME=<your-acr-name>              # lowercase letters and digits, globally unique
az group create -n rg-afc-dev -l $LOCATION
az group create -n rg-afc-shared -l $LOCATION
az acr create -n $ACR_NAME -g rg-afc-shared --sku Basic
```

### 2.3 Foundry project and model

In the [Foundry portal](https://ai.azure.com), create a project (it creates a Foundry resource
and resource group) and deploy a model such as `gpt-4o`. Note the **project endpoint**
(`https://<resource>.services.ai.azure.com/api/projects/<project>`), the **resource name**, its
**resource group**, and the **deployment name**.

### 2.4 Identity for GitHub Actions (OIDC)

GitHub repositories created after July 15, 2026 identify themselves with an **immutable
subject** that includes numeric IDs: `repo:<owner>@<owner-id>/<repo>@<repo-id>:environment:<env>`.
Get the IDs from `https://api.github.com/repos/<owner>/<repo>` (top-level `id` is the repo,
`owner.id` the owner), or copy the subject from a failed Azure login log. For this repo:

```bash
PREFIX='repo:DmaloneMN@87717617/Autonomous-Finance-Copilot@1304449469'
SUB_ID=$(az account show --query id -o tsv)

APP_ID=$(az ad app create --display-name afc-github-deploy --query appId -o tsv)
az ad sp create --id $APP_ID -o none
for env in build dev; do              # add staging and prod when you use them
  az ad app federated-credential create --id $APP_ID --parameters "{
    \"name\": \"github-$env\",
    \"issuer\": \"https://token.actions.githubusercontent.com\",
    \"subject\": \"$PREFIX:environment:$env\",
    \"audiences\": [\"api://AzureADTokenExchange\"]
  }"
done

# Create resources and role assignments in the app and shared resource groups
for rg in rg-afc-dev rg-afc-shared; do
  az role assignment create --assignee $APP_ID --role Owner \
    --scope /subscriptions/$SUB_ID/resourceGroups/$rg -o none
done
# Grant the app identity access to Foundry, which lives in its own resource group
az role assignment create --assignee $APP_ID --role "Role Based Access Control Administrator" \
  --scope /subscriptions/$SUB_ID/resourceGroups/<foundry-resource-group> -o none
```

Keep `APP_ID`, `SUB_ID` and your tenant ID (`az account show --query tenantId -o tsv`).

### 2.5 Sign-in app registration (Microsoft Entra ID)

The console and API sit behind Microsoft sign-in, built into Container Apps. The redirect
URI uses the app's address, which you get after the first deploy; until then use a
placeholder and update it in step 4.

```bash
AUTH_APP_ID=$(az ad app create --display-name "Close review console (dev)" \
  --sign-in-audience AzureADMyOrg --enable-id-token-issuance true --query appId -o tsv)
az ad sp create --id $AUTH_APP_ID -o none

# Only assigned users may sign in; assign yourself
SP_ID=$(az ad sp show --id $AUTH_APP_ID --query id -o tsv)
ME=$(az ad signed-in-user show --query id -o tsv)
az ad sp update --id $SP_ID --set appRoleAssignmentRequired=true
az rest --method POST --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$SP_ID/appRoleAssignedTo" \
  --body "{\"principalId\":\"$ME\",\"resourceId\":\"$SP_ID\",\"appRoleId\":\"00000000-0000-0000-0000-000000000000\"}"
echo "authClientId = $AUTH_APP_ID"
```

The client secret goes into the environment's Key Vault, which the first deploy creates
(step 4.2).

### 2.6 Fill in the parameter file

Edit `infra/bicep/parameters/dev.bicepparam`: registry, Foundry resource and resource group,
project endpoint, model deployment name, and `authClientId`. Leave `searchServiceName` and
`storageAccountName` out to get generated names, or set them to adopt existing resources.
The deploy workflow refuses to run while any `'<placeholder>'` value remains.

---

## 3. One-time GitHub setup

In the repo's **Settings**:

- **Environments:** create `build` and `dev` (and `staging`, `prod` with **Required reviewers**
  when you use them).
- **Secrets and variables → Actions → Variables** (the Variables tab, not Secrets):

| Variable | Value |
|---|---|
| `AZURE_CLIENT_ID` | `APP_ID` from step 2.4 |
| `AZURE_TENANT_ID` | Your tenant ID |
| `AZURE_SUBSCRIPTION_ID` | `SUB_ID` from step 2.4 |
| `ACR_NAME` | Your registry name, without `.azurecr.io` |

---

## 4. First deploy and data load

Do the first deploy by hand from Cloud Shell so you can see each step.

### 4.1 Build the image and preview the deploy

```bash
git clone https://github.com/DmaloneMN/Autonomous-Finance-Copilot.git && cd Autonomous-Finance-Copilot
export IMAGE_TAG=$(git rev-parse HEAD)
az acr build --registry <your-acr-name> --image autonomous-finance-copilot:$IMAGE_TAG .

az bicep build --file infra/bicep/main.bicep --stdout > /dev/null
az deployment group what-if -g rg-afc-dev \
  -f infra/bicep/main.bicep -p infra/bicep/parameters/dev.bicepparam
```

`what-if` lists what would be created or changed, without changing anything.

### 4.2 Store the sign-in secret, then deploy

The Key Vault must hold the secret before sign-in is turned on. On a brand-new environment,
deploy once with `authClientId = ''`, then:

```bash
KV=$(az keyvault list -g rg-afc-dev --query "[0].name" -o tsv)
az role assignment create --assignee $(az ad signed-in-user show --query id -o tsv) \
  --role "Key Vault Secrets Officer" --scope $(az keyvault show -n $KV --query id -o tsv) -o none
SECRET=$(az ad app credential reset --id $AUTH_APP_ID --append --display-name easy-auth \
  --years 1 --query password -o tsv)
az keyvault secret set --vault-name $KV -n easy-auth-client-secret --value "$SECRET" -o none

az deployment group create -g rg-afc-dev \
  -f infra/bicep/main.bicep -p infra/bicep/parameters/dev.bicepparam \
  --query properties.outputs -o json
```

Then point the sign-in redirect at the app:

```bash
FQDN=$(az containerapp show -g rg-afc-dev -n ca-afc-dev --query properties.configuration.ingress.fqdn -o tsv)
az ad app update --id $AUTH_APP_ID --web-redirect-uris "https://$FQDN/.auth/login/aad/callback"
```

### 4.3 Load the knowledge base and lakehouse

Your own account needs data access once: **Search Service Contributor** and **Search Index
Data Contributor** on the Search service, and **Storage Blob Data Contributor** on the storage
account.

```bash
pip install --user -q azure-search-documents azure-identity pandas deltalake pyarrow pydantic-settings
python3 -m src.knowledge.loader --endpoint https://<search-service>.search.windows.net
python3 -m src.lake.loader --account <storage-account>
```

Open `https://<app-address>/console`, sign in, and run a question for **2024-Q1**.

---

## 5. Everyday deploys

Push to `main`. **CI** (`.github/workflows/ci.yml`) lints, type-checks, validates the Bicep
and runs the tests; if it passes, **Deploy** (`.github/workflows/deploy.yml`) builds the image
in the registry, tagged with the commit SHA, deploys dev and checks `/health`.

Staging and prod: **Actions → Deploy → Run workflow**, pick the environment. Prod waits for
approval.

Re-run the loaders after changing `knowledge/*.md`, the sample datasets or
`src/lake/policy_rules.py`.

---

## 6. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `AADSTS700213: No matching federated identity record` | The GitHub OIDC subject doesn't match. Copy it from the error and update the federated credential (step 2.4). |
| `SubscriptionNotFound` creating a resource | A resource provider is off. Register it (step 2.1). |
| `InsufficientResourcesAvailable` for Search | The region is full. Set `searchLocation` to another region; the app can stay where it is. |
| `RoleAssignmentExists` during deploy | The same role was granted by hand earlier. Delete the manual assignment (`az role assignment delete --assignee <principal> --role <role> --scope <scope>`) and deploy again. |
| `Role 'Azure AI User' doesn't exist` | The role is now called **Foundry User**. Use its ID, `53ca6127-db72-4b80-b1b0-d745d6d5456d`. |
| Every request returns 500 with `get_logger() takes 1 positional argument` | An unpinned FastAPI/OpenTelemetry mismatch. Build from `requirements.lock` (the Dockerfile does). |
| 503 right after changing sign-in settings | Secret changes need a restart: `az containerapp revision restart`. |
| Agent errors mentioning `agents/read` permissions | The app identity lacks Foundry User on the Foundry resource. Check `foundryAccountName` and `foundryResourceGroup`. |
| Console shows "Lakehouse – no data" | The app can't read storage, or the loader hasn't run. Check the container role and run `src.lake.loader`. |
| Logs | `az containerapp logs show -g rg-afc-dev -n ca-afc-dev --type console --tail 100` |
