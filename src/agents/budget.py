"""Budget Agent implementation."""
from src.agents import metrics
from src.agents.base import BaseAgent
from src.agents.contracts import AgentContext, AgentResult
from src.agents.instructions import BUDGET_INSTRUCTIONS


class BudgetAgent(BaseAgent):
    agent_name = "budget-agent"

    async def run(self, context: AgentContext) -> AgentResult:
        response = await self.foundry_service.run_agent(
            name=self.agent_name,
            instructions=BUDGET_INSTRUCTIONS,
            user_input=context.query,
            context={"fiscal_period": context.fiscal_period, **context.inputs},
        )
        return AgentResult(
            agent_name=self.agent_name,
            summary=response["response"]["message"],
            metrics=metrics.budget(context.inputs.get("financial_data")),
            artifacts={"foundry_response": response},
        )
