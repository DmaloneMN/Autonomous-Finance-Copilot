"""Past analysis runs: list recent runs and reopen one (used by the dev console)."""
from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from src.core.deps import get_run_history_service
from src.services.run_history_service import RunHistoryService

router = APIRouter()


@router.get("")
async def list_runs(
    history: Annotated[RunHistoryService, Depends(get_run_history_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    if not history.configured:
        return {"configured": False, "runs": []}
    try:
        runs = await history.list(limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Couldn't read run history: {exc}") from exc
    return {"configured": True, "runs": runs}


@router.get("/{trace_id}")
async def get_run(
    trace_id: UUID,
    history: Annotated[RunHistoryService, Depends(get_run_history_service)],
) -> dict[str, Any]:
    if not history.configured:
        raise HTTPException(status_code=503, detail="Run history is not configured.")
    record = await history.get(str(trace_id))
    if record is None:
        raise HTTPException(status_code=404, detail="No run with that trace ID.")
    return record
