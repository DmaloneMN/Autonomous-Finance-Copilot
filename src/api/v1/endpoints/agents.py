"""Orchestrator agent endpoints: run an analysis, or stream its progress step by step."""
import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from src.agents.orchestrator import OrchestratorAgent
from src.core.deps import get_orchestrator
from src.core.exceptions import AgentError

router = APIRouter()


class AnalysisRequest(BaseModel):
    query: str = Field(..., description="Natural language finance question")
    fiscal_period: str = Field(..., description="Fiscal period such as 2026-Q1")
    context: dict[str, Any] = Field(
        default_factory=dict, description="Optional finance context payload"
    )


class AnalysisResponse(BaseModel):
    trace_id: str
    fiscal_period: str
    summary: str
    agent_outputs: dict[str, Any]
    evaluation: dict[str, Any]
    financial_data: dict[str, Any] = Field(
        default_factory=dict, description="Lakehouse figures the agents were given (overview)"
    )
    knowledge_sources: list[dict[str, Any]] = Field(
        default_factory=list, description="Knowledge-base passages the agents were given"
    )
    trace: list[dict[str, Any]] = Field(
        default_factory=list, description="Each step of the run with its status and duration"
    )


@router.post("/run", response_model=AnalysisResponse)
async def run_analysis(
    request: AnalysisRequest,
    orchestrator: Annotated[OrchestratorAgent, Depends(get_orchestrator)],
) -> AnalysisResponse:
    result = await orchestrator.analyze(request.query, request.fiscal_period, request.context)
    return AnalysisResponse(**result)


KEEPALIVE_SECONDS = 15


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


@router.post("/run/stream")
async def run_analysis_stream(
    request: AnalysisRequest,
    orchestrator: Annotated[OrchestratorAgent, Depends(get_orchestrator)],
) -> StreamingResponse:
    """Run an analysis and stream Server-Sent Events as each step starts and finishes.

    Event types: "plan" (the steps to expect), "step" (running / done / failed / skipped,
    with details when done), "result" (the same payload as POST /run) and "error".
    """
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def worker() -> None:
        try:
            result = await orchestrator.analyze(
                request.query, request.fiscal_period, request.context, on_event=queue.put
            )
            await queue.put({"type": "result", "data": AnalysisResponse(**result).model_dump()})
        except AgentError as exc:
            await queue.put({"type": "error", "agent": exc.agent, "detail": exc.message})
        except Exception as exc:  # noqa: BLE001
            await queue.put({"type": "error", "detail": str(exc)})
        finally:
            await queue.put(None)

    async def events() -> AsyncIterator[str]:
        task = asyncio.create_task(worker())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_SECONDS)
                except TimeoutError:
                    yield ": keep-alive\n\n"  # stops proxies closing an idle connection
                    continue
                if event is None:
                    break
                yield _sse(event)
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
