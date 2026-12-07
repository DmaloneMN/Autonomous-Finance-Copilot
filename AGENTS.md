# AGENTS.md

Guidance for AI coding assistants (GitHub Copilot, Claude Code, Codex and others) working in
this repository. Humans should start with `README.md` and `docs/DEPLOYMENT.md`.

## What this project is

A FastAPI service where an orchestrator runs five specialist finance agents (variance, budget,
forecast, vendor, anomaly) and an executive-summary agent. Each agent is a **Microsoft Foundry
prompt agent**, called through the `azure-ai-projects` 2.x SDK. Infrastructure is Bicep, deployed
to Azure Container Apps by GitHub Actions.

## Commands

| Task | Command |
|---|---|
| Install app + dev tools | `make install` |
| Lint + type-check (same as CI) | `make lint` (runs `ruff check src tests` and `mypy src`) |
| Tests (same as CI) | `make test` |
| Run locally | `az login`, then `make run-dev` (API docs at http://localhost:8000/docs) |
| Build a local lakehouse | `python -m src.lake.loader --local .lake` (then `LAKE_LOCAL_PATH=.lake`) |
| Validate Bicep | `az bicep build --file infra/bicep/main.bicep` |
| Re-pin dependencies | `make lock` (after editing dependencies in `pyproject.toml`; needs `uv`) |

Run `make lint` and `make test` before finishing any change. CI fails on any ruff or mypy error
(mypy runs in strict mode).

## Layout

| Path | What lives there |
|---|---|
| `src/agents/` | One file per agent; `instructions.py` holds every agent's prompt; `orchestrator.py` wires them together |
| `src/services/foundry_agent_service.py` | The only code that talks to Foundry: registers agent versions, calls the Responses API, retries |
| `src/services/` | Search (`search_service.py`), Gold-layer data for agents (`finance_data_service.py`), run history saved to the lake (`run_history_service.py`) |
| `src/lake/` | ADLS Gen2 lakehouse: `storage.py` (managed identity), `pipeline.py` (Bronze/Silver/Gold), `policy_rules.py` (thresholds), `loader.py` |
| `src/knowledge/` | Search index definition and loader for `knowledge/*.md` and the sample CSVs |
| `src/api/v1/endpoints/` | FastAPI routes: `POST /api/v1/agents/run`, `POST /api/v1/agents/run/stream` (step-by-step events), `GET /api/v1/system/status`, `GET /api/v1/runs` and `/runs/{trace_id}` (history) |
| `src/web/console.html` | Dev console at `/console` (not served when `APP_ENV=production`): runs a question and shows each step live |
| `tests/unit/` | Unit tests; Foundry is faked in `test_foundry_agent_service.py` (reuse `_service()`) |
| `infra/bicep/` | `main.bicep`, `modules/` (cross-resource-group role assignments), `parameters/<env>.bicepparam` |
| `.github/workflows/` | `ci.yml` (lint, types, Bicep, tests), `deploy.yml` + `deploy-environment.yml` |
| `.github/skills/` | Step-by-step skills for common tasks in this repo (see below) |

## Conventions

- **Dependencies are pinned in `requirements.lock`.** The Docker image installs exactly those
  versions and CI tests against them. After changing `pyproject.toml`, run `make lock` and commit
  both files. Never build the image from unpinned dependencies.

- Python 3.11, async everywhere in request paths. Use `azure.ai.projects.aio` and
  `azure.identity.aio`, never the sync clients, inside the app.
- Never call Foundry from an agent directly; go through `FoundryAgentService.run_agent`.
- Tests must not need Azure credentials. Fake clients the way `tests/unit/test_foundry_agent_service.py` does.
- Agent prompts go in `src/agents/instructions.py`, not inline in agent classes.
- The five specialists run in parallel (`AGENT_CONCURRENCY`); the executive agent then
  synthesizes their `specialist_findings`. Keep that fan-out / fan-in shape.
- Agents report metrics computed from Gold data (`src/agents/metrics.py`), never hardcoded numbers.
  Policy thresholds live in `src/lake/policy_rules.py` and must match `knowledge/*.md`.
- No secrets in the repo. App secrets come from Key Vault via Bicep; CI uses GitHub OIDC with no
  stored passwords. `.env` is local only and git-ignored.

## Deployment facts that are easy to get wrong

- **Pushing to `main` deploys dev.** CI runs first; `deploy.yml` only runs if CI passes. Staging
  and prod are manual (Actions → Deploy → Run workflow), and prod requires approval.
- **GitHub OIDC uses the immutable subject format** for this repo:
  `repo:DmaloneMN@87717617/Autonomous-Finance-Copilot@1304449469:environment:<env>`.
  An Azure federated credential (or AWS trust policy) written as `repo:DmaloneMN/Autonomous-Finance-Copilot:...`
  will fail with `AADSTS700213`.
- **The Foundry resource lives in its own resource group** (`rg-dmalone132-2100`, West US 3),
  not in `rg-afc-shared`. The registry is in `rg-afc-shared`; dev resources are in `rg-afc-dev`.
- `foundryProjectEndpoint` must be the project endpoint
  (`https://<resource>.services.ai.azure.com/api/projects/<project>`), with nothing after the project name.
- Dev scales to zero, so the first request after a quiet period takes 10–30 seconds.
- **Dev is behind Microsoft Entra sign-in** (Container Apps authentication). Only `/health` is
  open. The app reads the user from `X-MS-CLIENT-PRINCIPAL-*` headers (`src/core/identity.py`);
  scripts calling the API need a bearer token, or use the console in a browser.

## When a GitHub Actions run fails

Diagnose from the failing step's log before changing anything (see the
`debug-failed-deploy` skill). Most deploy failures are Azure configuration (credentials, roles,
resource names) and are fixed in Azure or in `infra/bicep/parameters/`, **not** by editing docs.
Do not open a pull request that only rewrites documentation in response to a failed run.

## Skills in this repo

| Skill | Use it when |
|---|---|
| `deploy-dev` | Shipping a change to the dev environment and checking it worked |
| `debug-failed-deploy` | A CI or Deploy workflow run failed |
| `add-finance-agent` | Adding a new specialist agent to the orchestrator |
