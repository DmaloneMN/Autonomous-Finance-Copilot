---
name: add-finance-agent
description: Add a new specialist finance agent (for example cash-flow, AP aging or headcount) to the orchestrator, with its prompt, class, wiring and tests. Use when the user asks for a new agent or a new kind of finance analysis.
---

# Add a specialist finance agent

Every specialist follows the same pattern as `src/agents/budget.py`. Example below adds a
`cash-flow-agent`; substitute your own name throughout.

## 1. Write the prompt

Add a constant to `src/agents/instructions.py` (keep lines under 100 characters):

```python
CASH_FLOW_INSTRUCTIONS = """
You are the Cash Flow Agent.
Analyze operating, investing and financing cash flows for the fiscal period.
Highlight liquidity risks and explain the main drivers in plain business language.
"""
```

Changing this text later is safe: `FoundryAgentService` notices and publishes a new agent
version in Foundry automatically.

## 2. Create the agent class

New file `src/agents/cash_flow.py`:

```python
"""Cash Flow Agent implementation."""
from src.agents.base import BaseAgent
from src.agents.contracts import AgentContext, AgentResult
from src.agents.instructions import CASH_FLOW_INSTRUCTIONS


class CashFlowAgent(BaseAgent):
    agent_name = "cash-flow-agent"   # lowercase, hyphenated; becomes the Foundry agent name

    async def run(self, context: AgentContext) -> AgentResult:
        response = await self.foundry_service.run_agent(
            name=self.agent_name,
            instructions=CASH_FLOW_INSTRUCTIONS,
            user_input=context.query,
            context={"fiscal_period": context.fiscal_period, **context.inputs},
        )
        return AgentResult(
            agent_name=self.agent_name,
            summary=response["response"]["message"],
            metrics={},
            artifacts={"foundry_response": response},
        )
```

Use the model's answer (`response["response"]["message"]`) for `summary`. Do not hardcode
metric values; leave `metrics` empty until the agent returns structured output.

## 3. Wire it into the orchestrator

In `src/agents/orchestrator.py`:

1. Import `CashFlowAgent`.
2. In `__init__`, add `self.cash_flow_agent = CashFlowAgent(foundry_service)`.
3. Add `self.cash_flow_agent` to the list in `_run_specialists`.

## 4. Update the scorer

`src/evaluation/scorer.py` divides by a hardcoded `6` (5 specialists + executive summary).
Raise it by one for each specialist you add. The same `6` appears in
`tests/unit/test_evaluation.py` (three places: `round(1 / 6, 2)`, `round(3 / 6, 2)` and
`round(count / 6, 2)`); update those to match, or the evaluation tests fail.

## 5. Tests

- Add `tests/unit/test_cash_flow_agent.py` using the fakes from
  `tests/unit/test_foundry_agent_service.py`:
  ```python
  from src.agents.cash_flow import CashFlowAgent
  from src.agents.contracts import AgentContext
  from tests.unit.test_foundry_agent_service import _service


  async def test_cash_flow_agent_uses_model_answer() -> None:
      service, agents, _ = _service()
      result = await CashFlowAgent(service).run(
          AgentContext(fiscal_period="2026-Q1", query="Cash position?", trace_id="t")
      )
      assert result.agent_name == "cash-flow-agent"
      assert result.summary == "Spend is 4% over budget."   # the fake's reply
      assert agents.created[0]["name"] == "cash-flow-agent"
  ```
- In `tests/unit/test_orchestrator.py`, raise the expected call and agent counts (currently 7)
  by one.

## 6. Check and ship

```bash
make lint
make test
```

Then follow the `deploy-dev` skill. The new agent is created in Foundry on its first call after
deploy; no infrastructure change is needed.
