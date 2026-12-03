# Copilot instructions

Read `AGENTS.md` at the repository root first. It is the single source of truth for commands,
layout, conventions and deployment facts. The rules that matter most:

- Run `make lint` and `make test` before finishing; CI fails on any ruff or strict mypy error.
- Agents call Foundry only through `src/services/foundry_agent_service.py`, using the async SDK.
- Tests must not need Azure credentials; fake the Foundry clients.
- When a workflow run fails, find the cause in the failing step's log. Deploy failures are
  usually Azure configuration (OIDC subject, role assignments, resource names). Fix them in
  `infra/bicep/parameters/` or describe the Azure change needed. Do not open documentation-only
  pull requests in response to a failed run.
- This repo's OIDC subject uses the immutable format
  `repo:DmaloneMN@87717617/Autonomous-Finance-Copilot@1304449469:environment:<env>`.

Task-specific skills are in `.github/skills/`.
