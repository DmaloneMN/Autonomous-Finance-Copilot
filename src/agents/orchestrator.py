"""Orchestrator Agent coordinating all specialist agents."""
from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from typing import Any

from src.agents.anomaly_detection import AnomalyDetectionAgent
from src.agents.base import BaseAgent
from src.agents.budget import BudgetAgent
from src.agents.contracts import AgentContext, AgentResult
from src.agents.executive_summary import ExecutiveSummaryAgent
from src.agents.forecast import ForecastAgent
from src.agents.instructions import ORCHESTRATOR_INSTRUCTIONS
from src.agents.variance_analysis import VarianceAnalysisAgent
from src.agents.vendor_analysis import VendorAnalysisAgent
from src.evaluation.scorer import EvaluationScorer
from src.services.finance_data_service import FinanceDataService
from src.services.foundry_agent_service import FoundryAgentService
from src.services.search_service import SearchService

logger = logging.getLogger(__name__)

KNOWLEDGE_TOP_K = 5


class OrchestratorAgent(BaseAgent):
    agent_name = "orchestrator-agent"

    def __init__(
        self,
        foundry_service: FoundryAgentService,
        search_service: SearchService | None = None,
        finance_data: FinanceDataService | None = None,
    ) -> None:
        super().__init__(foundry_service)
        self.search_service = search_service
        self.finance_data = finance_data
        self.variance_agent = VarianceAnalysisAgent(foundry_service)
        self.budget_agent = BudgetAgent(foundry_service)
        self.forecast_agent = ForecastAgent(foundry_service)
        self.vendor_agent = VendorAnalysisAgent(foundry_service)
        self.anomaly_agent = AnomalyDetectionAgent(foundry_service)
        self.executive_agent = ExecutiveSummaryAgent(foundry_service)
        self.scorer = EvaluationScorer()

    async def analyze(
        self, query: str, fiscal_period: str, inputs: dict[str, Any]
    ) -> dict[str, Any]:
        """Run the full multi-agent analysis and return the API response payload."""
        trace_id = str(uuid.uuid4())
        knowledge = await self._retrieve_knowledge(query)
        if knowledge:
            inputs = {**inputs, "knowledge": knowledge}
        financial_data = await self._load_financial_data(fiscal_period)
        if financial_data is not None:
            inputs = {**inputs, "financial_data": financial_data}
        context = AgentContext(
            fiscal_period=fiscal_period,
            query=query,
            trace_id=trace_id,
            inputs=inputs,
        )
        orchestrator_response = await self.foundry_service.run_agent(
            name=self.agent_name,
            instructions=ORCHESTRATOR_INSTRUCTIONS,
            user_input=query,
            context={"fiscal_period": fiscal_period, **inputs},
        )
        results = await self._run_specialists(context)
        executive_result = await self.executive_agent.run(context)
        all_results = [*results, executive_result]
        evaluation = self.scorer.score(all_results)
        return {
            "trace_id": trace_id,
            "fiscal_period": fiscal_period,
            "summary": executive_result.summary,
            "agent_outputs": {
                "orchestrator": orchestrator_response,
                **{result.agent_name: self._serialize_result(result) for result in all_results},
            },
            "evaluation": evaluation,
            "financial_data": self._data_overview(financial_data),
            "knowledge_sources": [
                {key: doc.get(key) for key in ("id", "title", "category", "source")}
                for doc in knowledge
            ],
        }

    async def _load_financial_data(self, fiscal_period: str) -> dict[str, Any] | None:
        """Fetch Gold-layer figures for the period; never fail the analysis over it."""
        if self.finance_data is None or not self.finance_data.configured:
            return None
        try:
            return await self.finance_data.snapshot(fiscal_period)
        except Exception:  # noqa: BLE001
            logger.exception("financial_data_load_failed")
            return None

    @staticmethod
    def _data_overview(financial_data: dict[str, Any] | None) -> dict[str, Any]:
        if financial_data is None:
            return {"source": None, "data_available": False}
        overview: dict[str, Any] = {
            "source": "lakehouse",
            "data_available": financial_data.get("data_available", False),
        }
        for key in ("totals", "exception_counts", "available_periods"):
            if key in financial_data:
                overview[key] = financial_data[key]
        return overview

    async def _retrieve_knowledge(self, query: str) -> list[dict[str, Any]]:
        """Fetch relevant policy and reference passages; never fail the analysis over it."""
        if self.search_service is None or not self.search_service.configured:
            return []
        try:
            return await self.search_service.search(query, top=KNOWLEDGE_TOP_K)
        except Exception:  # noqa: BLE001
            logger.exception("knowledge_retrieval_failed")
            return []

    async def _run_specialists(self, context: AgentContext) -> list[AgentResult]:
        agents: Iterable[BaseAgent] = [
            self.variance_agent,
            self.budget_agent,
            self.forecast_agent,
            self.vendor_agent,
            self.anomaly_agent,
        ]
        results: list[AgentResult] = []
        for agent in agents:
            results.append(await agent.run(context))
        return results

    async def run(self, context: AgentContext) -> AgentResult:
        """BaseAgent interface: run the analysis for an existing shared context."""
        result = await self.analyze(context.query, context.fiscal_period, context.inputs)
        return AgentResult(
            agent_name=self.agent_name,
            summary=result["summary"],
            metrics=result["evaluation"],
            artifacts=result["agent_outputs"],
        )

    def _serialize_result(self, result: AgentResult) -> dict[str, Any]:
        return {
            "summary": result.summary,
            "metrics": result.metrics,
            "artifacts": result.artifacts,
        }
