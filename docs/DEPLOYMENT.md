# Deployment Guide

This guide covers running Autonomous Finance Copilot locally and deploying it to Azure
with GitHub Actions.

- [1. Run locally](#1-run-locally)
- [2. One-time Azure setup](#2-one-time-azure-setup)
- [3. One-time GitHub setup](#3-one-time-github-setup)
- [4. Deploy](#4-deploy)
- [5. Troubleshooting](#5-troubleshooting)

## What gets deployed

| Created by `infra/bicep/main.bicep` (per environment) | Must already exist (shared) |
|---|---|
| User-assigned managed identity | Azure Container Registry (ACR) |
| Container Apps environment + Container App | Microsoft Foundry resource and project |
| Log Analytics workspace | A model deployment in that project (e.g. `gpt-4o`) |
| Key Vault, holding the Search key and ADLS connection string | Microsoft Fabric workspace / lakehouse (optional) |
| Azure AI Search service | |

The app signs in to Foundry, Key Vault and ACR with its managed identity, so no API
keys for those services are stored anywhere. The template grants the identity:

| Role | Scope | Why |
|---|---|---|
| AcrPull | Container registry | Pull the app image |
| Azure AI User (Foundry User) | Foundry resource | Create agent versions and run agents |
| Key Vault Secrets User | Key Vault | Read the Search key and ADLS connection string |

Environments, one resource group each:

| Environment | Resource group | Replicas | Search SKU | Deploys |
|---|---|---|---|---|
| dev | `rg-afc-dev` | 0–2 (scales to zero) | free | Automatically after CI passes on `main` |
| staging | `rg-afc-staging` | 2–4 | basic | Manually, from the Actions tab |
| prod | `rg-afc-prod` | 3–6 | standard | Manually, then a reviewer approves |

**Only using dev?** In steps 2.1 and 2.3, create and grant only `rg-afc-dev` (plus the shared
group), and in step 3 create only the `build` and `dev` environments. Add the others when
you need them.

---

## 1. Run locally

Prerequisites: Python 3.11+, the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli),
and access to a Foundry project.

```bash
git clone https://github.com/DmaloneMN/Autonomous-Finance-Copilot.git
cd Autonomous-Finance-Copilot
cp .env.example .env          # then fill in FOUNDRY_PROJECT_ENDPOINT and FOUNDRY_AGENT_MODEL
make install                  # pip install -e .[dev]
az login                      # the app uses your Azure CLI sign-in locally
make run-dev                  # http://localhost:8000/docs
```

Your own Azure account needs the **Azure AI User** role on the Foundry resource to run agents.

Before pushing, run the same checks CI runs:

```bash
make lint
make test
```

### Run with Docker Compose

`make run` starts the API, Prometheus (http://localhost:9090) and Grafana (http://localhost:3001).
The container has no Azure CLI, so `az login` doesn't carry into it. To call Foundry from
Docker, create a service principal with the Azure AI User role on the Foundry resource and set
`AZURE_TENANT_ID`, `AZURE_CLIENT_ID` and `AZURE_CLIENT_SECRET` in `.env`. Also set
`GRAFANA_ADMIN_PASSWORD`.

---

## 2. One-time Azure setup

Replace the `<placeholders>` and run these with the Azure CLI. You need **Owner** (or
Contributor plus Role Based Access Control Administrator) on the subscription, because the
template creates role assignments.

### 2.1 Resource groups and registry

```bash
LOCATION=eastus2
for env in dev staging prod; do
  az group create --name rg-afc-$env --location $LOCATION
done

az group create --name rg-afc-shared --location $LOCATION
az acr create --name <your-acr-name> --resource-group rg-afc-shared --sku Basic
```

### 2.2 Foundry project and model

In the [Foundry portal](https://ai.azure.com), create (or pick) a Foundry resource and
project, and deploy a chat model such as `gpt-4o`. Note:

- the **project endpoint** (`https://<resource>.services.ai.azure.com/api/projects/<project>`)
- the **Foundry resource name** and its **resource group**
- the **model deployment name**

### 2.3 Identity for GitHub Actions (OIDC, no stored secrets)

This repository's OIDC subject includes immutable owner and repository IDs. The
following setup uses the authenticated [GitHub CLI](https://cli.github.com/) to look
them up. For a fork or a repository with customized OIDC claims, use the exact subject
reported in that environment's Azure login logs instead; older repositories may use
the name-only format.

```bash
REPO=DmaloneMN/Autonomous-Finance-Copilot
OWNER=${REPO%%/*}
REPO_NAME=${REPO#*/}
OWNER_ID=$(gh api "repos/$REPO" --jq '.owner.id')
REPO_ID=$(gh api "repos/$REPO" --jq '.id')
SUB_ID=$(az account show --query id -o tsv)

APP_ID=$(az ad app create --display-name afc-github-deploy --query appId -o tsv)
az ad sp create --id $APP_ID

# Trust GitHub Actions for each GitHub environment the workflows use
for env in build dev staging prod; do
  az ad app federated-credential create --id $APP_ID --parameters "{
    \"name\": \"github-$env\",
    \"issuer\": \"https://token.actions.githubusercontent.com\",
    \"subject\": \"repo:$OWNER@$OWNER_ID/$REPO_NAME@$REPO_ID:environment:$env\",
    \"audiences\": [\"api://AzureADTokenExchange\"]
  }"
done

# Owner on the app resource groups (creates resources and role assignments)
for env in dev staging prod; do
  az role assignment create --assignee $APP_ID --role Owner \
    --scope /subscriptions/$SUB_ID/resourceGroups/rg-afc-$env
done

# Build images in ACR and grant AcrPull on it
az role assignment create --assignee $APP_ID --role Owner \
  --scope /subscriptions/$SUB_ID/resourceGroups/rg-afc-shared

# Grant the app identity access to Foundry
az role assignment create --assignee $APP_ID --role "Role Based Access Control Administrator" \
  --scope /subscriptions/$SUB_ID/resourceGroups/<foundry-resource-group>
```

Keep `APP_ID`, your tenant ID (`az account show --query tenantId -o tsv`) and `SUB_ID` for
the next step.

If the app already exists, use the existing `AZURE_CLIENT_ID` as `APP_ID` rather than
creating a new app. List its credentials and compare them with the issuer, audience,
and subject printed by the failed Azure login step:

```bash
APP_ID="<existing AZURE_CLIENT_ID>"
az ad app federated-credential list --id "$APP_ID"
```

For example, to fix the `build` credential for this repository, first set `REPO`,
`OWNER`, `REPO_NAME`, `OWNER_ID`, and `REPO_ID` as above, then run:

```bash
az ad app federated-credential update --id "$APP_ID" \
  --federated-credential-id github-build --parameters "{
    \"issuer\": \"https://token.actions.githubusercontent.com\",
    \"subject\": \"repo:$OWNER@$OWNER_ID/$REPO_NAME@$REPO_ID:environment:build\",
    \"audiences\": [\"api://AzureADTokenExchange\"]
  }"
```

Use the actual credential name or ID if it differs, or create the credential as above
if it is missing. Update the credentials for `dev`, `staging`, and `prod` similarly
when used, matching each environment's token exactly. An Azure administrator must
apply these changes before rerunning the failed deployment.

### 2.4 Fill in the parameter files

Edit `infra/bicep/parameters/dev.bicepparam`, `staging.bicepparam` and `prod.bicepparam`,
replacing every `<placeholder>` with your ACR, Foundry and Fabric values. These files hold
no secrets; the ADLS connection string comes from a GitHub secret at deploy time.

---

## 3. One-time GitHub setup

In the repo, under **Settings → Environments**, create four environments:

| Environment | Settings |
|---|---|
| `build` | none |
| `dev` | none |
| `staging` | none |
| `prod` | **Required reviewers**: add yourself, so prod waits for approval |

Under **Settings → Secrets and variables → Actions → Variables**, add repository variables:

| Variable | Value |
|---|---|
| `AZURE_CLIENT_ID` | `APP_ID` from step 2.3 |
| `AZURE_TENANT_ID` | Your tenant ID |
| `AZURE_SUBSCRIPTION_ID` | `SUB_ID` from step 2.3 |
| `ACR_NAME` | Your registry name, without `.azurecr.io` |

Optional: if you use ADLS, add an **environment secret** `ADLS_CONNECTION_STRING` to each
of `dev`, `staging` and `prod`.

---

## 4. Deploy

Push to `main`. The pipeline then:

1. **CI** (`.github/workflows/ci.yml`): lint, type-check, validate the Bicep, run tests.
2. **Deploy** (`.github/workflows/deploy.yml`), only if CI passed:
   1. builds the image in ACR, tagged with the commit SHA
   2. deploys **dev**, then checks `/health`

Staging and prod never deploy automatically. To deploy one, go to **Actions → Deploy → Run
workflow**, pick the environment, and run it. Prod then waits for a reviewer to approve.

Dev scales to zero when idle, so the first request after a quiet period takes about
10–30 seconds while the app starts.

The app URL is printed in each deploy job's summary. To find it later:

```bash
az containerapp show -g rg-afc-dev -n ca-afc-dev \
  --query properties.configuration.ingress.fqdn -o tsv
```

### Deploying by hand (without GitHub Actions)

```bash
TAG=$(git rev-parse HEAD)
az acr build --registry <your-acr-name> --image autonomous-finance-copilot:$TAG .
IMAGE_TAG=$TAG az deployment group create \
  --resource-group rg-afc-dev \
  --template-file infra/bicep/main.bicep \
  --parameters infra/bicep/parameters/dev.bicepparam
```

---

## 5. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Deploy fails with `AuthorizationFailed` on a role assignment | The GitHub identity lacks Owner / RBAC Administrator on that resource group (step 2.3). |
| Azure login fails with `AADSTS70021` or `AADSTS700213` | The federated credential does not match the token. Compare the exact issuer, audience, and subject in the Azure login logs with the credential; see step 2.3. |
| New revision fails to pull the image or read secrets right after the first deploy | Role assignments can take a few minutes to take effect. Re-run the deploy job. |
| Agent calls return 401/403 | The app identity is missing **Azure AI User** on the Foundry resource, or `foundryAccountName` points at the wrong resource. |
| `/health` works but analysis calls fail | Check `FOUNDRY_PROJECT_ENDPOINT` and that `foundryAgentModel` matches a model deployment name in the project. |
| Logs | `az containerapp logs show -g rg-afc-dev -n ca-afc-dev --follow`, or the Log Analytics workspace `log-afc-<env>`. |
