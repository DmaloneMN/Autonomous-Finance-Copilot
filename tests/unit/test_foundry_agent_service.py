"""Unit tests for FoundryAgentService using in-memory fakes for the Foundry clients."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest
from azure.core.exceptions import ResourceNotFoundError

from src.core.exceptions import AgentError
from src.services.foundry_agent_service import FoundryAgentService


class _FakeAgents:
    def __init__(self) -> None:
        self.live: dict[str, dict[str, str]] = {}  # name -> metadata of latest version
        self.created: list[dict[str, Any]] = []

    async def get(self, *, agent_name: str) -> Any:
        if agent_name not in self.live:
            raise ResourceNotFoundError("not found")
        latest = SimpleNamespace(metadata=self.live[agent_name])
        return SimpleNamespace(versions=SimpleNamespace(latest=latest))

    async def create_version(self, *, agent_name: str, definition: Any, metadata: dict) -> Any:
        self.created.append({"name": agent_name, "definition": definition, "metadata": metadata})
        self.live[agent_name] = metadata
        return SimpleNamespace(name=agent_name, version=str(len(self.created)))


class _FakeResponses:
    def __init__(self, failures: list[Exception] | None = None) -> None:
        self.failures = list(failures or [])
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)
        annotation = SimpleNamespace(
            type="url_citation", title="Policy", url="https://x", file_id=None
        )
        return SimpleNamespace(
            id="resp_123",
            output_text="Spend is 4% over budget.",
            output=[SimpleNamespace(content=[SimpleNamespace(annotations=[annotation])])],
            usage=SimpleNamespace(input_tokens=10, output_tokens=5, total_tokens=15),
        )


def _service(failures: list[Exception] | None = None) -> tuple[FoundryAgentService, Any, Any]:
    agents = _FakeAgents()
    responses = _FakeResponses(failures)
    service = FoundryAgentService(
        project_client=SimpleNamespace(agents=agents),
        openai_client=SimpleNamespace(responses=responses),
        model="gpt-4o",
        retry_max_wait=0,
    )
    return service, agents, responses


def _rate_limit_error() -> openai.RateLimitError:
    request = httpx.Request("POST", "https://example/openai/v1/responses")
    return openai.RateLimitError(
        "throttled", response=httpx.Response(429, request=request), body=None
    )


async def _run(service: FoundryAgentService, instructions: str = "Analyze budget") -> dict:
    return await service.run_agent(
        name="budget-agent",
        instructions=instructions,
        user_input="Summarize spend variance",
        context={"fiscal_period": "2026-Q1"},
    )


async def test_run_agent_returns_model_output() -> None:
    service, _, responses = _service()
    result = await _run(service)

    assert result["agent"] == "budget-agent"
    assert result["status"] == "completed"
    assert result["response"]["message"] == "Spend is 4% over budget."
    assert result["response"]["run_id"] == "resp_123"
    assert result["response"]["citations"][0]["url"] == "https://x"
    assert result["response"]["usage"]["total_tokens"] == 15

    call = responses.calls[0]
    expected_ref = {"name": "budget-agent", "type": "agent_reference"}
    assert call["extra_body"]["agent_reference"] == expected_ref
    assert "2026-Q1" in call["input"]


async def test_agent_registered_once_and_reused() -> None:
    service, agents, responses = _service()
    await _run(service)
    await _run(service)

    assert len(agents.created) == 1
    assert agents.created[0]["definition"].instructions == "Analyze budget"
    assert len(responses.calls) == 2


async def test_existing_matching_agent_is_not_republished() -> None:
    service, agents, _ = _service()
    await _run(service)

    fresh, _, _ = _service()
    fresh._project_client = SimpleNamespace(agents=agents)  # same Foundry project, new process
    await _run(fresh)

    assert len(agents.created) == 1


async def test_changed_instructions_publish_new_version() -> None:
    service, agents, _ = _service()
    await _run(service, instructions="v1")
    await _run(service, instructions="v2")

    assert [c["definition"].instructions for c in agents.created] == ["v1", "v2"]


async def test_transient_errors_are_retried() -> None:
    service, _, responses = _service(failures=[_rate_limit_error(), _rate_limit_error()])
    result = await _run(service)

    assert result["status"] == "completed"
    assert len(responses.calls) == 3


async def test_persistent_failure_raises_agent_error() -> None:
    service, _, responses = _service(failures=[_rate_limit_error()] * 10)

    with pytest.raises(AgentError) as exc_info:
        await _run(service)

    assert exc_info.value.agent == "budget-agent"
    assert len(responses.calls) == service.max_attempts


async def test_non_transient_errors_are_not_retried() -> None:
    service, _, responses = _service(failures=[ValueError("bad request")])

    with pytest.raises(AgentError):
        await _run(service)

    assert len(responses.calls) == 1
