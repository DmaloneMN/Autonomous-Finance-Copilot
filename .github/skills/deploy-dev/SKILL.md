---
name: deploy-dev
description: Ship a change to the dev environment on Azure and confirm it works. Use when the user wants to deploy, release or push a change to dev, or asks whether their change is live.
---

# Deploy to dev

Dev deploys automatically when a commit lands on `main` and CI passes. There is no separate
deploy command for dev.

## 1. Check locally first

```bash
make lint     # ruff check src tests + mypy src (strict)
make test
```

If Bicep or a `.bicepparam` file changed, also run:

```bash
az bicep build --file infra/bicep/main.bicep --stdout > /dev/null
az bicep build-params --file infra/bicep/parameters/dev.bicepparam --stdout > /dev/null
```

Fix every error before pushing. CI runs the same checks and blocks the deploy if any fail.

## 2. Push to main

Commit and push (or merge a pull request) to `main`. This starts:

1. **CI** (`.github/workflows/ci.yml`): lint, type-check, Bicep validation, tests.
2. **Deploy** (`.github/workflows/deploy.yml`), only if CI passed:
   - `build` job: Azure login (OIDC), then `az acr build` tags the image with the commit SHA.
   - `deploy` job (`deploy-environment.yml`): `az deployment group create` against
     `rg-afc-dev` with `infra/bicep/parameters/dev.bicepparam`, then polls `/health`.

To redeploy without a code change: **Actions → Deploy → Run workflow → branch `main`,
environment `dev`**. Do not use "Re-run jobs" on an old run; that redeploys the old commit.

## 3. Confirm it worked

- The `deploy` job summary prints the app URL. To find it later:
  ```bash
  az containerapp show -g rg-afc-dev -n ca-afc-dev \
    --query properties.configuration.ingress.fqdn -o tsv
  ```
- `GET <url>/health` should return healthy. Dev scales to zero, so allow 10–30 seconds on the
  first request.
- Exercise the agents: `POST <url>/api/v1/agents/run` with
  `{"query": "Why did operating expenses rise this quarter?", "fiscal_period": "2026-Q1"}`.
  A response with output from every agent means Foundry calls work end to end.

## If it fails

Use the `debug-failed-deploy` skill. Read the failing step's log first; do not guess.
