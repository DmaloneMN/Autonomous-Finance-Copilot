"""Orchestrator Agent coordinating all specialist agents."""
from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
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

EventSink = Callable[[dict[str, Any]], Awaitable[None]]

# The steps of one analysis, in order, with the labels the dev console shows.
STEPS: list[tuple[str, str]] = [
    ("knowledge", "Search policies and reference data"),
    ("financial_data", "Load lakehouse figures"),
    ("orchestrator-agent", "Orchestrator plans the analysis"),
    ("variance-analysis-agent", "Variance analysis"),
    ("budget-agent", "Budget review"),
    ("forecast-agent", "Forecast"),
    ("vendor-analysis-agent", "Vendor risk"),
    ("anomaly-detection-agent", "Anomalies and exceptions"),
    ("executive-summary-agent", "Executive summary"),
    ("evaluation", "Check grounding"),
]
STEP_LABELS = dict(STEPS)


class _Tracker:
    """Times each step, keeps a trace, and streams progress events to an optional sink."""

    def __init__(self, sink: EventSink | None) -> None:
        self.sink = sink
        self.trace: list[dict[str, Any]] = []

    async def emit(self, event: dict[str, Any]) -> None:
        if self.sink is not None:
            await self.sink(event)

    async def skip(self, step: str, reason: str) -> None:
        record = {"step": step, "label": STEP_LABELS[step], "status": "skipped",
                  "duration_ms": 0, "reason": reason}
        self.trace.append(record)
        await self.emit({"type": "step", **record})

    @asynccontextmanager
    async def step(self, step: str) -> AsyncIterator[dict[str, Any]]:
        record: dict[str, Any] = {"step": step, "label": STEP_LABELS[step]}
        await self.emit({"type": "step", **record, "status": "running"})
        details: dict[str, Any] = {}
        start = time.perf_counter()
        try:
            yield details
        except Exception as exc:
            record.update(status="failed", error=str(exc),
                          duration_ms=round((time.perf_counter() - start) * 1000))
            self.trace.append(record)
            await self.emit({"type": "step", **record})
            raise
        record.update(status="done", duration_ms=round((time.perf_counter() - start) * 1000))
        self.trace.append(record)
        await self.emit({"type": "step", **record, "details": details})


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
        self,
        query: str,
        fiscal_period: str,
        inputs: dict[str, Any],
        on_event: EventSink | None = None,
    ) -> dict[str, Any]:
        """Run the full multi-agent analysis and return the API response payload.

        on_event, if given, receives progress events as each step starts and finishes
        (used by the streaming endpoint behind the dev console).
        """
        trace_id = str(uuid.uuid4())
        tracker = _Tracker(on_event)
        await tracker.emit({
            "type": "plan",
            "trace_id": trace_id,
            "steps": [{"step": step, "label": label} for step, label in STEPS],
        })

        knowledge: list[dict[str, Any]] = []
        if self.search_service is None or not self.search_service.configured:
            await tracker.skip("knowledge", "Search is not configured")
        else:
            async with tracker.step("knowledge") as details:
                knowledge = await self._retrieve_knowledge(query)
                details["passages"] = [
                    {key: doc.get(key) for key in ("title", "category", "source", "score")}
                    for doc in knowledge
                ]
        if knowledge:
            inputs = {**inputs, "knowledge": knowledge}

        financial_data: dict[str, Any] | None = None
        if self.finance_data is None or not self.finance_data.configured:
            await tracker.skip("financial_data", "The lakehouse is not configured")
        else:
            async with tracker.step("financial_data") as details:
                financial_data = await self._load_financial_data(fiscal_period)
                details["snapshot"] = financial_data
        if financial_data is not None:
            inputs = {**inputs, "financial_data": financial_data}

        context = AgentContext(
            fiscal_period=fiscal_period,
            query=query,
            trace_id=trace_id,
            inputs=inputs,
        )
        async with tracker.step(self.agent_name) as details:
            orchestrator_response = await self.foundry_service.run_agent(
                name=self.agent_name,
                instructions=ORCHESTRATOR_INSTRUCTIONS,
                user_input=query,
                context={"fiscal_period": fiscal_period, **inputs},
            )
            details["summary"] = orchestrator_response["response"]["message"]
            details["usage"] = orchestrator_response["response"].get("usage")

        results: list[AgentResult] = []
        for agent in [*self._specialists(), self.executive_agent]:
            async with tracker.step(agent.agent_name) as details:
                result = await agent.run(context)
                details.update(self._step_details(result))
            results.append(result)
        executive_result = results[-1]

        async with tracker.step("evaluation") as details:
            evaluation = self.scorer.score(results)
            details["evaluation"] = evaluation

        return {
            "trace_id": trace_id,
            "fiscal_period": fiscal_period,
            "summary": executive_result.summary,
            "agent_outputs": {
                "orchestrator": orchestrator_response,
                **{result.agent_name: self._serialize_result(result) for result in results},
            },
            "evaluation": evaluation,
            "financial_data": self._data_overview(financial_data),
            "knowledge_sources": [
                {key: doc.get(key) for key in ("id", "title", "category", "source")}
                for doc in knowledge
            ],
            "trace": tracker.trace,
        }

    def _specialists(self) -> list[BaseAgent]:
        return [
            self.variance_agent,
            self.budget_agent,
            self.forecast_agent,
            self.vendor_agent,
            self.anomaly_agent,
        ]

    @staticmethod
    def _step_details(result: AgentResult) -> dict[str, Any]:
        response = result.artifacts.get("foundry_response", {}).get("response", {})
        return {
            "summary": result.summary,
            "metrics": result.metrics,
            "usage": response.get("usage"),
            "citations": response.get("citations", []),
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
