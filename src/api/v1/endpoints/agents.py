"""Orchestrator agent endpoints: run an analysis, or stream its progress step by step."""
import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from src.agents.orchestrator import OrchestratorAgent
from src.core.deps import get_orchestrator, get_run_history_service
from src.core.exceptions import AgentError
from src.core.identity import User, current_user
from src.services.run_history_service import RunHistoryService, utc_now

router = APIRouter()
log = structlog.get_logger(__name__)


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
    usage: dict[str, Any] = Field(
        default_factory=dict, description="Tokens used and estimated model cost for the run"
    )
    requested_by: str | None = Field(
        None, description="Signed-in user who asked, when Entra sign-in is enabled"
    )


def _audit(user: User | None, request: AnalysisRequest, mode: str) -> None:
    """Record who asked what, for the audit trail in the container logs."""
    log.info(
        "analysis_requested",
        user=user.name if user else None,
        user_id=user.id if user else None,
        fiscal_period=request.fiscal_period,
        query=request.query[:500],
        mode=mode,
    )


class _RunRecorder:
    """Collects a run's progress events and saves the run to history when it ends."""

    def __init__(
        self,
        request: AnalysisRequest,
        user: User | None,
        history: RunHistoryService,
        forward: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.request, self.user, self.history, self.forward = request, user, history, forward
        self.events: list[dict[str, Any]] = []
        self.started_at = utc_now()
        self._start = time.perf_counter()

    async def sink(self, event: dict[str, Any]) -> None:
        self.events.append(event)
        if self.forward is not None:
            await self.forward(event)

    @property
    def trace_id(self) -> str:
        plan = next((e for e in self.events if e.get("type") == "plan"), None)
        return str(plan["trace_id"]) if plan else str(uuid.uuid4())

    async def finish(
        self, result: dict[str, Any] | None = None, error: str | None = None
    ) -> None:
        await self.history.save(
            RunHistoryService.build_record(
                trace_id=self.trace_id,
                started_at=self.started_at,
                duration_ms=round((time.perf_counter() - self._start) * 1000),
                query=self.request.query,
                fiscal_period=self.request.fiscal_period,
                requested_by=self.user.name if self.user else None,
                events=self.events,
                result=result,
                error=error,
            )
        )


@router.post("/run", response_model=AnalysisResponse)
async def run_analysis(
    request: AnalysisRequest,
    orchestrator: Annotated[OrchestratorAgent, Depends(get_orchestrator)],
    user: Annotated[User | None, Depends(current_user)],
    history: Annotated[RunHistoryService, Depends(get_run_history_service)],
) -> AnalysisResponse:
    _audit(user, request, "run")
    recorder = _RunRecorder(request, user, history)
    try:
        result = await orchestrator.analyze(
            request.query, request.fiscal_period, request.context, on_event=recorder.sink
        )
    except Exception as exc:
        await recorder.finish(error=str(exc))
        raise
    response = AnalysisResponse(**result, requested_by=user.name if user else None)
    await recorder.finish(result=response.model_dump())
    return response


KEEPALIVE_SECONDS = 15


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


@router.post("/run/stream")
async def run_analysis_stream(
    request: AnalysisRequest,
    orchestrator: Annotated[OrchestratorAgent, Depends(get_orchestrator)],
    user: Annotated[User | None, Depends(current_user)],
    history: Annotated[RunHistoryService, Depends(get_run_history_service)],
) -> StreamingResponse:
    """Run an analysis and stream Server-Sent Events as each step starts and finishes.

    Event types: "plan" (the steps to expect), "step" (running / done / failed / skipped,
    with details when done), "result" (the same payload as POST /run) and "error".
    """
    _audit(user, request, "stream")
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    recorder = _RunRecorder(request, user, history, forward=queue.put)

    async def worker() -> None:
        try:
            result = await orchestrator.analyze(
                request.query, request.fiscal_period, request.context, on_event=recorder.sink
            )
            response = AnalysisResponse(**result, requested_by=user.name if user else None)
            data = response.model_dump()
            await queue.put({"type": "result", "data": data})
            await recorder.finish(result=data)
        except AgentError as exc:
            await queue.put({"type": "error", "agent": exc.agent, "detail": exc.message})
            await recorder.finish(error=f"{exc.agent}: {exc.message}")
        except Exception as exc:  # noqa: BLE001
            await queue.put({"type": "error", "detail": str(exc)})
            await recorder.finish(error=str(exc))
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
