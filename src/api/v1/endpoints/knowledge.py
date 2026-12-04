"""Search the finance knowledge base directly (useful for checking what agents will see)."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from src.core.deps import get_search_service
from src.services.search_service import SearchService

router = APIRouter()


class KnowledgeSearchResponse(BaseModel):
    query: str
    count: int
    results: list[dict[str, Any]]


@router.get("/search", response_model=KnowledgeSearchResponse)
async def search_knowledge(
    search_service: Annotated[SearchService, Depends(get_search_service)],
    q: Annotated[str, Query(min_length=1, description="Search text")],
    top: Annotated[int, Query(ge=1, le=20)] = 5,
    category: Annotated[
        str | None, Query(description="policy, procedure, vendor or transaction")
    ] = None,
) -> KnowledgeSearchResponse:
    if not search_service.configured:
        raise HTTPException(status_code=503, detail="Knowledge search is not configured.")
    try:
        results = await search_service.search(q, top=top, category=category)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Knowledge search failed: {exc}") from exc
    return KnowledgeSearchResponse(query=q, count=len(results), results=results)
