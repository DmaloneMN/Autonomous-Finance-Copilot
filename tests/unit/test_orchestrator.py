"""The orchestrator runs every agent through one shared FoundryAgentService."""
from __future__ import annotations

from src.agents.orchestrator import OrchestratorAgent
from tests.unit.test_foundry_agent_service import _service


async def test_orchestrator_runs_all_agents_on_shared_service() -> None:
    service, agents, responses = _service()
    result = await OrchestratorAgent(foundry_service=service).analyze(
        query="Why did Q1 spend rise?", fiscal_period="2026-Q1", inputs={}
    )

    # orchestrator + 5 specialists + executive summary
    assert len(responses.calls) == 7
    assert len(agents.created) == 7
    assert result["fiscal_period"] == "2026-Q1"
    assert "orchestrator" in result["agent_outputs"]
