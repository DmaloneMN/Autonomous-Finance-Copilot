"""What the running app is connected to (used by the dev console header)."""
from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends

from src.config import settings
from src.core.deps import get_finance_data_service, get_search_service
from src.core.identity import LOGOUT_URL, User, current_user
from src.services.finance_data_service import FinanceDataService
from src.services.search_service import SearchService

router = APIRouter()


@router.get("/status")
async def system_status(
    search: Annotated[SearchService, Depends(get_search_service)],
    finance_data: Annotated[FinanceDataService, Depends(get_finance_data_service)],
    user: Annotated[User | None, Depends(current_user)],
) -> dict[str, Any]:
    lakehouse: dict[str, Any] = {"configured": finance_data.configured, "periods": []}
    if finance_data.configured:
        lakehouse["location"] = finance_data.storage.location
        try:
            lakehouse["periods"] = await finance_data.available_periods()
        except Exception as exc:  # noqa: BLE001
            lakehouse["error"] = str(exc)[:300]
    return {
        "env": settings.app_env,
        "version": settings.app_version,
        "foundry": {
            "configured": bool(settings.foundry_project_endpoint),
            "host": urlparse(settings.foundry_project_endpoint).hostname,
            "model": settings.foundry_agent_model,
        },
        "search": {
            "configured": search.configured,
            "host": urlparse(search.endpoint).hostname if search.endpoint else None,
            "index": search.index_name,
        },
        "lakehouse": lakehouse,
        "user": user.public() if user else None,
        "logout_url": LOGOUT_URL if user else None,
    }
