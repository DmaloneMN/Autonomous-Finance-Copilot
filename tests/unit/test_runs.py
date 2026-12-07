"""Tests for parallel agents, fan-in to the executive, cost, and run history."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from src.agents.orchestrator import OrchestratorAgent, estimate_cost_usd
from src.core.deps import get_orchestrator, get_run_history_service
from src.lake.storage import LakeStorage
from src.main import app
from src.services.foundry_agent_service import FoundryAgentService
from src.services.run_history_service import RunHistoryService
from tests.unit.test_foundry_agent_service import _FakeAgents, _service

SPECIALISTS = {
    "variance-analysis-agent", "budget-agent", "forecast-agent",
    "vendor-analysis-agent", "anomaly-detection-agent",
}


class _SlowResponses:
    """Fake model that takes 0.2 s per call and records how many calls overlap."""

    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0
        self.inputs: dict[str, str] = {}

    async def create(self, **kwargs: Any) -> Any:
        name = kwargs["extra_body"]["agent_reference"]["name"]
        self.inputs[name] = kwargs["input"]
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.2)
        self.active -= 1
        return SimpleNamespace(
            id=f"resp-{name}", output_text=f"Findings from {name}.", output=[],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=200, total_tokens=1200),
        )


def _slow_service() -> tuple[FoundryAgentService, _SlowResponses]:
    responses = _SlowResponses()
    service = FoundryAgentService(
        project_client=SimpleNamespace(agents=_FakeAgents()),  # type: ignore[arg-type]
        openai_client=SimpleNamespace(responses=responses),  # type: ignore[arg-type]
        model="gpt-4o",
    )
    return service, responses


# ── parallel fan-out, fan-in, cost ───────────────────────────────────────────


async def test_specialists_run_in_parallel_and_feed_the_executive() -> None:
    foundry, responses = _slow_service()
    start = time.perf_counter()
    result = await OrchestratorAgent(foundry_service=foundry).analyze(
        query="q", fiscal_period="2024-Q1", inputs={}
    )
    elapsed = time.perf_counter() - start

    # orchestrator (0.2) + 5 specialists at once (0.2) + executive (0.2); sequential is 1.4 s
    assert responses.max_active == 5
    assert elapsed < 1.0
    executive_input = responses.inputs["executive-summary-agent"]
    for name in SPECIALISTS:
        assert f"Findings from {name}." in executive_input
    assert "specialist_findings" not in responses.inputs["budget-agent"]
    assert [t["step"] for t in result["trace"]][3:8] == [
        "variance-analysis-agent", "budget-agent", "forecast-agent",
        "vendor-analysis-agent", "anomaly-detection-agent",
    ]


async def test_concurrency_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.config import settings

    monkeypatch.setattr(settings, "agent_concurrency", 2)
    foundry, responses = _slow_service()
    await OrchestratorAgent(foundry_service=foundry).analyze(
        query="q", fiscal_period="2024-Q1", inputs={}
    )
    assert responses.max_active == 2


async def test_usage_and_cost() -> None:
    foundry, _ = _slow_service()
    result = await OrchestratorAgent(foundry_service=foundry).analyze(
        query="q", fiscal_period="2024-Q1", inputs={}
    )
    usage = result["usage"]
    assert usage["model_calls"] == 7
    assert usage["input_tokens"] == 7000 and usage["output_tokens"] == 1400
    # 7,000 in x 0.0025/1k + 1,400 out x 0.01/1k
    assert usage["estimated_cost_usd"] == pytest.approx(0.0315)
    assert set(usage["by_agent"]) == SPECIALISTS | {"orchestrator-agent",
                                                    "executive-summary-agent"}


def test_estimate_cost() -> None:
    assert estimate_cost_usd(1_000_000, 1_000_000) == pytest.approx(12.5)


# ── history storage ──────────────────────────────────────────────────────────


def _record(trace_id: str, started: str, error: str | None = None) -> dict[str, Any]:
    from datetime import datetime

    return RunHistoryService.build_record(
        trace_id=trace_id,
        started_at=datetime.fromisoformat(started),
        duration_ms=1234,
        query="Which vendors are risky?",
        fiscal_period="2024-Q1",
        requested_by="dmalone132@gmail.com",
        events=[{"type": "plan", "trace_id": trace_id, "steps": []}],
        result=None if error else {
            "summary": "All good.\n\nDetails follow.",
            "usage": {"total_tokens": 900, "estimated_cost_usd": 0.004},
            "agent_outputs": {"executive-summary-agent": {"metrics": {
                "narrative_confidence": 1.0, "grounded_figures_pct": 100.0}}},
        },
        error=error,
    )


async def test_history_save_list_get(tmp_path: Path) -> None:
    history = RunHistoryService(LakeStorage(account_name="", local_path=tmp_path))
    old = "11111111-1111-4111-8111-111111111111"
    new = "22222222-2222-4222-8222-222222222222"
    await history.save(_record(old, "2026-12-06T10:00:00+00:00"))
    await history.save(_record(new, "2026-12-07T09:30:00+00:00", error="model unavailable"))

    files = sorted(p.name for p in (tmp_path / "history" / "runs").rglob("*.json"))
    assert files == [f"20261206T100000-{old}.json", f"20261207T093000-{new}.json"]

    runs = await history.list()
    assert [r["trace_id"] for r in runs] == [new, old]  # newest first
    assert runs[0]["status"] == "failed" and runs[0]["error"] == "model unavailable"
    assert runs[1]["summary_preview"] == "All good. Details follow."
    assert runs[1]["grounding"]["grounded_figures_pct"] == 100.0
    assert "events" not in runs[1]

    full = await history.get(old)
    assert full is not None and full["events"][0]["type"] == "plan"
    assert await history.get("33333333-3333-4333-8333-333333333333") is None


async def test_history_save_never_raises(tmp_path: Path) -> None:
    class Broken(LakeStorage):
        def write_text(self, path: str, text: str) -> None:
            raise OSError("disk full")

    history = RunHistoryService(Broken(account_name="", local_path=tmp_path))
    await history.save(_record("44444444-4444-4444-8444-444444444444",
                               "2026-12-07T09:30:00+00:00"))


def test_local_paths_cannot_escape_the_lake(tmp_path: Path) -> None:
    storage = LakeStorage(account_name="", local_path=tmp_path)
    with pytest.raises(ValueError):
        storage.write_text("../outside.json", "{}")


# ── endpoints ────────────────────────────────────────────────────────────────


@pytest.fixture()
async def client(tmp_path: Path) -> AsyncClient:  # type: ignore[misc]
    foundry, _, _ = _service()
    history = RunHistoryService(LakeStorage(account_name="", local_path=tmp_path))
    app.dependency_overrides[get_orchestrator] = lambda: OrchestratorAgent(foundry_service=foundry)
    app.dependency_overrides[get_run_history_service] = lambda: history
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


async def test_runs_are_recorded_and_replayable(client: AsyncClient) -> None:
    body = {"query": "Q1 review", "fiscal_period": "2024-Q1"}
    headers = {"X-MS-CLIENT-PRINCIPAL-NAME": "dmalone132@gmail.com"}
    stream = await client.post("/api/v1/agents/run/stream", json=body, headers=headers)
    trace_id = json.loads(stream.text.split("data: ", 2)[1].split("\n")[0])["trace_id"]
    await client.post("/api/v1/agents/run", json=body)

    runs = (await client.get("/api/v1/runs")).json()
    assert runs["configured"] and len(runs["runs"]) == 2
    saved = (await client.get(f"/api/v1/runs/{trace_id}")).json()
    assert saved["requested_by"] == "dmalone132@gmail.com"
    assert saved["events"][0]["type"] == "plan"
    assert saved["result"]["usage"]["model_calls"] == 7


async def test_run_endpoint_errors(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/runs/not-a-uuid")).status_code == 422
    missing = "55555555-5555-4555-8555-555555555555"
    assert (await client.get(f"/api/v1/runs/{missing}")).status_code == 404
