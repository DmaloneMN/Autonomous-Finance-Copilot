---
name: debug-failed-deploy
description: Diagnose and fix a failed CI or Deploy GitHub Actions run for this repo, including Azure login (OIDC), Bicep deployment, image pull and Foundry errors. Use when a workflow run is red or the deployed app is unhealthy.
---

# Debug a failed CI or Deploy run

## Rules

1. Find the failing job and step, and read its log. Quote the exact error line.
2. Match it against the table below. Most deploy failures are Azure configuration, fixed in
   Azure or in `infra/bicep/parameters/<env>.bicepparam`.
3. Do **not** respond to a failed run by opening a pull request that only edits documentation.
   If the fix is an Azure change the agent cannot make, state the exact command for the user to run.

## Which workflow failed?

- **CI** (`ci.yml`): a code problem. Reproduce with `make lint` and `make test`, or the Bicep
  checks in the `deploy-dev` skill, and fix the code.
- **Deploy → build**: usually Azure login or the registry.
- **Deploy → deploy**: usually the Bicep deployment, permissions or app health.

## Known errors

| Error in the log | Cause | Fix |
|---|---|---|
| `AADSTS700213: No matching federated identity record found for presented assertion subject '...'` | The Entra app's federated credential subject doesn't match the token. This repo uses GitHub's **immutable** subject format. | Copy the subject from the error and update the credential (below). |
| `AADSTS70021` | Same cause as above (older wording). | Same fix. |
| `AuthorizationFailed` ... `roleAssignments/write` | The deploy identity can't create role assignments in that resource group. | Grant it Owner, or Role Based Access Control Administrator, on that resource group. |
| `ResourceNotFound` / `ResourceGroupNotFound` for the Foundry account or registry | Wrong name or resource group in `dev.bicepparam`. | Foundry is in `rg-dmalone132-2100`; the registry is in `rg-afc-shared`. Correct `foundryResourceGroup` / `acrResourceGroup`. |
| `MissingSubscriptionRegistration` | A resource provider isn't enabled on the subscription. | `az provider register --namespace <Microsoft.X>` (App, ContainerRegistry, OperationalInsights, Search, KeyVault, CognitiveServices, ManagedIdentity). |
| Free Search SKU quota / "only one free service" | Each subscription may have only one free Azure AI Search service. | Set `searchSku = 'basic'` in the `.bicepparam`. |
| Revision fails to pull the image or read Key Vault secrets on first deploy | New role assignments take a few minutes to take effect. | Wait 2–5 minutes, then run the deploy again. |
| `/health` smoke test times out | App crashed on start, or cold start from zero. | `az containerapp logs show -g rg-afc-dev -n ca-afc-dev --follow` |
| Agent calls return 401/403 | App identity lacks **Azure AI User** (Foundry User) on the Foundry resource. | Check `foundryAccountName` / `foundryResourceGroup`; redeploy so `modules/foundry-access.bicep` grants the role. |
| Agent calls return 404 | Wrong endpoint or model name. | `foundryProjectEndpoint` must end at `/api/projects/<project>`; `foundryAgentModel` must match a deployment name: `az cognitiveservices account deployment list -n dmalone132-2109-resource -g rg-dmalone132-2100 --query "[].name" -o tsv` |

## Fixing the OIDC subject

The subject GitHub sends for this repo is:

```
repo:DmaloneMN@87717617/Autonomous-Finance-Copilot@1304449469:environment:<env>
```

where `<env>` is the GitHub environment of the failing job (`build`, `dev`, `staging` or `prod`).
`APP_ID` is the `AZURE_CLIENT_ID` repository variable.

```bash
APP_ID=<AZURE_CLIENT_ID>
PREFIX='repo:DmaloneMN@87717617/Autonomous-Finance-Copilot@1304449469'
ENV=build   # the failing job's environment

# Update an existing credential (use "create" without --federated-credential-id if it doesn't exist)
az ad app federated-credential update --id $APP_ID \
  --federated-credential-id github-$ENV --parameters "{
    \"name\": \"github-$ENV\",
    \"issuer\": \"https://token.actions.githubusercontent.com\",
    \"subject\": \"$PREFIX:environment:$ENV\",
    \"audiences\": [\"api://AzureADTokenExchange\"]
  }"

az ad app federated-credential list --id $APP_ID --query "[].subject" -o tsv
```

In Git Bash on Windows, run `export MSYS_NO_PATHCONV=1` first so `/subscriptions/...` arguments
aren't rewritten as Windows paths. Azure Cloud Shell doesn't need it.
