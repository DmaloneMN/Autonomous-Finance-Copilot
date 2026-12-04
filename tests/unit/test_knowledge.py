"""Tests for knowledge documents, SearchService and knowledge-grounded orchestration."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from src.agents.orchestrator import OrchestratorAgent
from src.core.deps import get_search_service
from src.knowledge.documents import all_documents, make_key, markdown_documents
from src.knowledge.index_schema import build_index
from src.main import app
from src.services.search_service import SearchService
from tests.unit.test_foundry_agent_service import _service

VALID_KEY = re.compile(r"^[A-Za-z0-9_\-=]+$")


# ── fakes ────────────────────────────────────────────────────────────────────


class _FakeResults:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = iter(rows)

    def __aiter__(self) -> _FakeResults:
        return self

    async def __anext__(self) -> dict[str, Any]:
        try:
            return next(self._rows)
        except StopIteration:
            raise StopAsyncIteration from None


class _FakeSearchClient:
    def __init__(self, rows: list[dict[str, Any]] | None = None, fail: bool = False) -> None:
        self.rows = rows or []
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def search(self, **kwargs: Any) -> _FakeResults:
        self.calls.append(kwargs)
        if self.fail:
            raise RuntimeError("search unavailable")
        return _FakeResults(self.rows)


POLICY_ROW = {
    "id": "kb-variance",
    "title": "Budget Variance Policy (sample): Materiality thresholds",
    "content": "A variance is material above 10% and USD 10,000. " * 100,
    "category": "policy",
    "source": "knowledge/variance-thresholds.md",
    "@search.score": 3.2,
}


def _search_service(fake: _FakeSearchClient) -> SearchService:
    return SearchService(endpoint="https://x.search.windows.net", client=fake)  # type: ignore[arg-type]


# ── documents and index ──────────────────────────────────────────────────────


def test_all_documents_have_valid_unique_keys() -> None:
    docs = all_documents()
    keys = [doc["id"] for doc in docs]
    assert len(keys) == len(set(keys))
    assert all(VALID_KEY.match(key) for key in keys)
    assert {doc["category"] for doc in docs} == {"policy", "procedure", "vendor", "transaction"}


def test_markdown_split_by_section(tmp_path: Path) -> None:
    (tmp_path / "travel.md").write_text(
        "<!-- category: procedure -->\n# Travel\n\nintro\n\n## Flights\nEconomy only.\n\n"
        "## Hotels\nUp to USD 250.\n\n## Empty\n",
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text("# Readme\n## Ignored\ntext\n", encoding="utf-8")
    docs = list(markdown_documents(tmp_path))
    assert [doc["title"] for doc in docs] == ["Travel: Flights", "Travel: Hotels"]
    assert all(doc["category"] == "procedure" for doc in docs)
    assert docs[1]["content"] == "Up to USD 250."


def test_make_key_replaces_unsafe_characters() -> None:
    key = make_key("kb", "Expense Policy", "Limits & Approvals")
    assert key == "kb-expense-policy-limits---approvals"


def test_index_schema_fields() -> None:
    index = build_index("finance-knowledge")
    fields = {field.name: field for field in index.fields}
    assert set(fields) == {"id", "title", "content", "category", "source", "tags"}
    assert fields["id"].key
    assert fields["category"].filterable


# ── SearchService ────────────────────────────────────────────────────────────


async def test_search_trims_content_and_maps_fields() -> None:
    fake = _FakeSearchClient([POLICY_ROW])
    results = await _search_service(fake).search("material variance", top=3)

    assert len(results) == 1
    assert results[0]["title"] == POLICY_ROW["title"]
    assert results[0]["score"] == 3.2
    assert len(results[0]["content"]) == 1200
    assert fake.calls[0]["top"] == 3
    assert fake.calls[0]["filter"] is None


async def test_search_category_filter_is_escaped() -> None:
    fake = _FakeSearchClient()
    await _search_service(fake).search("x", category="vendor's")
    assert fake.calls[0]["filter"] == "category eq 'vendor''s'"


def test_unconfigured_service() -> None:
    assert not SearchService(endpoint="").configured


# ── orchestrator grounding ───────────────────────────────────────────────────


async def test_orchestrator_passes_knowledge_to_agents() -> None:
    foundry, _, responses = _service()
    search = _search_service(_FakeSearchClient([POLICY_ROW]))

    result = await OrchestratorAgent(foundry_service=foundry, search_service=search).analyze(
        query="Is the cloud variance material?", fiscal_period="2026-Q1", inputs={}
    )

    assert result["knowledge_sources"] == [
        {
            "id": "kb-variance",
            "title": POLICY_ROW["title"],
            "category": "policy",
            "source": "knowledge/variance-thresholds.md",
        }
    ]
    # Every agent call (orchestrator + specialists + executive) sees the policy text.
    assert len(responses.calls) == 7
    assert all("Materiality thresholds" in call["input"] for call in responses.calls)


async def test_orchestrator_continues_when_search_fails() -> None:
    foundry, _, responses = _service()
    search = _search_service(_FakeSearchClient(fail=True))

    result = await OrchestratorAgent(foundry_service=foundry, search_service=search).analyze(
        query="q", fiscal_period="2026-Q1", inputs={}
    )

    assert result["knowledge_sources"] == []
    assert len(responses.calls) == 7


# ── /api/v1/knowledge/search ─────────────────────────────────────────────────


@pytest.fixture()
async def client() -> AsyncClient:  # type: ignore[misc]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


async def test_knowledge_endpoint_returns_results(client: AsyncClient) -> None:
    app.dependency_overrides[get_search_service] = lambda: _search_service(
        _FakeSearchClient([POLICY_ROW])
    )
    response = await client.get("/api/v1/knowledge/search", params={"q": "variance"})
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["results"][0]["category"] == "policy"


async def test_knowledge_endpoint_503_when_not_configured(client: AsyncClient) -> None:
    app.dependency_overrides[get_search_service] = lambda: SearchService(endpoint="")
    response = await client.get("/api/v1/knowledge/search", params={"q": "variance"})
    assert response.status_code == 503


def test_loader_dry_run_lists_documents(capsys: pytest.CaptureFixture[str]) -> None:
    from src.knowledge.loader import main

    assert main(["--endpoint", "https://x.search.windows.net", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert f"{len(all_documents())} documents." in out
    assert "Vendor profile: Microsoft Azure" in out
