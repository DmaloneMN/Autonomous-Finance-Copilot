"""Tests for the dev console: streaming endpoint, status, grounding check and citations."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from src.agents import metrics
from src.agents.orchestrator import STEPS, OrchestratorAgent
from src.core.deps import get_finance_data_service, get_orchestrator, get_search_service
from src.knowledge.documents import all_documents
from src.lake import pipeline
from src.lake.policy_rules import RULE_CITATIONS
from src.lake.storage import LakeStorage
from src.main import app
from src.services.finance_data_service import FinanceDataService
from src.services.search_service import SearchService
from tests.unit.test_foundry_agent_service import _service


@pytest.fixture(scope="module")
def lake(tmp_path_factory: pytest.TempPathFactory) -> LakeStorage:
    storage = LakeStorage(account_name="", local_path=tmp_path_factory.mktemp("lake"))
    pipeline.run_pipeline(storage)
    return storage


@pytest.fixture()
async def client(lake: LakeStorage) -> AsyncClient:  # type: ignore[misc]
    foundry, _, _ = _service()
    data = FinanceDataService(lake)
    app.dependency_overrides[get_orchestrator] = lambda: OrchestratorAgent(
        foundry_service=foundry, finance_data=data
    )
    app.dependency_overrides[get_finance_data_service] = lambda: data
    app.dependency_overrides[get_search_service] = lambda: SearchService(endpoint="")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


def _events(body: str) -> list[dict[str, Any]]:
    return [
        json.loads(line[len("data: "):])
        for line in body.splitlines()
        if line.startswith("data: ")
    ]


# ── citations stay in sync with the knowledge base ───────────────────────────


def test_every_exception_rule_cites_a_real_passage() -> None:
    titles = {doc["title"] for doc in all_documents()}
    missing = {rule: title for rule, title in RULE_CITATIONS.items() if title not in titles}
    assert not missing, f"Policy titles not in knowledge/*.md: {missing}"


def test_expired_contract_wording_is_not_overstated(lake: LakeStorage) -> None:
    exceptions = lake.read_table("gold", "policy_exceptions")
    detail = exceptions[exceptions["rule"] == "expired_contract"]["detail"].iloc[0]
    assert "No payments after expiry in 2024-Q1 (last payment 2024-01-10)" in detail
    assert "2024-03-29" in detail


# ── grounding check ──────────────────────────────────────────────────────────


async def test_grounding_scores_real_and_made_up_figures(lake: LakeStorage) -> None:
    snapshot = await FinanceDataService(lake).snapshot("2024-Q1")
    good = (
        "EXEC-008 spent USD 45,780 against 30,000 (+52.6%) in 2024 "
        "[Budget Variance Policy (sample): Escalation]."
    )
    bad = "EXEC-008 spent USD 99,999 (+61.2%) [Made Up Policy]."

    assert metrics.grounding(good, snapshot, []) == {
        "grounded_figures_pct": 100.0,
        "figures_checked": 3,
        "citations": 1,
        "unknown_citations": 0,
        "narrative_confidence": 1.0,
    }
    result = metrics.grounding(bad, snapshot, [])
    assert result["grounded_figures_pct"] == 0.0
    assert result["unknown_citations"] == 1
    assert result["narrative_confidence"] == 0.0


def test_grounding_without_figures_or_citations() -> None:
    assert metrics.grounding("Nothing to check here.", None, None)["narrative_confidence"] == 1.0


# ── trace and streaming ──────────────────────────────────────────────────────


async def test_analyze_returns_trace(lake: LakeStorage) -> None:
    foundry, _, _ = _service()
    events: list[dict[str, Any]] = []

    async def sink(event: dict[str, Any]) -> None:
        events.append(event)

    result = await OrchestratorAgent(
        foundry_service=foundry, finance_data=FinanceDataService(lake)
    ).analyze(query="q", fiscal_period="2024-Q1", inputs={}, on_event=sink)

    assert [t["step"] for t in result["trace"]] == [step for step, _ in STEPS]
    assert result["trace"][0]["status"] == "skipped"  # no Search configured
    assert all(t["status"] == "done" for t in result["trace"][1:])
    assert events[0]["type"] == "plan"
    done = [e for e in events if e.get("status") == "done"]
    assert done[0]["details"]["snapshot"]["data_available"]


async def test_stream_endpoint_emits_steps_and_result(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/agents/run/stream", json={"query": "q", "fiscal_period": "2024-Q1"}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _events(response.text)
    assert events[0]["type"] == "plan"
    assert events[-1]["type"] == "result"
    assert events[-1]["data"]["financial_data"]["totals"]["actual_usd"] == pytest.approx(257_520)
    finished = {e["step"] for e in events if e.get("status") in {"done", "skipped"}}
    assert finished == {step for step, _ in STEPS}


async def test_stream_endpoint_reports_agent_failure(client: AsyncClient) -> None:
    foundry, _, _ = _service(failures=[ValueError("model unavailable")])
    app.dependency_overrides[get_orchestrator] = lambda: OrchestratorAgent(foundry_service=foundry)
    response = await client.post(
        "/api/v1/agents/run/stream", json={"query": "q", "fiscal_period": "2024-Q1"}
    )
    events = _events(response.text)
    assert any(e.get("status") == "failed" for e in events)
    assert events[-1]["type"] == "error"
    assert events[-1]["agent"] == "orchestrator-agent"


# ── status and console ───────────────────────────────────────────────────────


async def test_status_reports_connections(client: AsyncClient) -> None:
    status = (await client.get("/api/v1/system/status")).json()
    assert status["lakehouse"] == {
        "configured": True, "periods": ["2024-Q1"], "location": status["lakehouse"]["location"]
    }
    assert status["search"]["configured"] is False


async def test_console_page_served(client: AsyncClient) -> None:
    response = await client.get("/console")
    assert response.status_code == 200
    assert "Close review console" in response.text
    assert (await client.get("/")).headers["location"] == "/console"


def test_console_file_exists() -> None:
    assert (Path(__file__).resolve().parents[2] / "src" / "web" / "console.html").is_file()
