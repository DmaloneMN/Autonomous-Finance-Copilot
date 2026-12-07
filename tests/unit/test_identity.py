"""Tests for reading the signed-in user from Container Apps authentication headers."""
from __future__ import annotations

import base64
import json

import pytest
from httpx import ASGITransport, AsyncClient

from src.agents.orchestrator import OrchestratorAgent
from src.core.deps import get_finance_data_service, get_orchestrator, get_search_service
from src.main import app
from src.services.finance_data_service import FinanceDataService
from src.services.search_service import SearchService
from tests.unit.test_foundry_agent_service import _service


def _principal(name: str) -> str:
    payload = {"auth_typ": "aad", "claims": [{"typ": "name", "val": name},
                                             {"typ": "roles", "val": "Finance.Read"}]}
    return base64.b64encode(json.dumps(payload).encode()).decode().rstrip("=")


SIGNED_IN = {
    "X-MS-CLIENT-PRINCIPAL-NAME": "dmalone132@gmail.com",
    "X-MS-CLIENT-PRINCIPAL-ID": "8d1c-user-object-id",
    "X-MS-CLIENT-PRINCIPAL-IDP": "aad",
    "X-MS-CLIENT-PRINCIPAL": _principal("D Malone"),
}


@pytest.fixture()
async def client() -> AsyncClient:  # type: ignore[misc]
    foundry, _, _ = _service()
    app.dependency_overrides[get_orchestrator] = lambda: OrchestratorAgent(foundry_service=foundry)
    app.dependency_overrides[get_search_service] = lambda: SearchService(endpoint="")
    app.dependency_overrides[get_finance_data_service] = lambda: FinanceDataService(
        cache_seconds=0
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


async def test_status_shows_signed_in_user(client: AsyncClient) -> None:
    status = (await client.get("/api/v1/system/status", headers=SIGNED_IN)).json()
    assert status["user"] == {
        "name": "D Malone",
        "username": "dmalone132@gmail.com",
        "id": "8d1c-user-object-id",
        "provider": "aad",
    }
    assert status["logout_url"].startswith("/.auth/logout")


async def test_status_without_sign_in(client: AsyncClient) -> None:
    status = (await client.get("/api/v1/system/status")).json()
    assert status["user"] is None and status["logout_url"] is None


async def test_run_records_requester(client: AsyncClient) -> None:
    body = {"query": "q", "fiscal_period": "2024-Q1"}
    signed = (await client.post("/api/v1/agents/run", json=body, headers=SIGNED_IN)).json()
    anonymous = (await client.post("/api/v1/agents/run", json=body)).json()
    assert signed["requested_by"] == "dmalone132@gmail.com"
    assert anonymous["requested_by"] is None


async def test_bad_principal_header_is_ignored(client: AsyncClient) -> None:
    headers = {**SIGNED_IN, "X-MS-CLIENT-PRINCIPAL": "not-base64-json!!"}
    status = (await client.get("/api/v1/system/status", headers=headers)).json()
    assert status["user"]["name"] == "dmalone132@gmail.com"  # falls back to the username
