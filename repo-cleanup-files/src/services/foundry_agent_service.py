"""High-level service wrapper for Microsoft Foundry Agent Service.

Lifecycle per agent name:
  1. On first use, look up the agent in the Foundry project.
  2. If it doesn't exist, or its model/instructions changed, publish a new version.
  3. Invoke it through the project's OpenAI-compatible Responses API using an
     ``agent_reference``, retrying transient failures.

Clients are created lazily, so importing the app or running unit tests needs no
Azure credentials.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import TYPE_CHECKING, Any

import openai
from azure.ai.projects.models import PromptAgentDefinition
from azure.core.exceptions import ResourceNotFoundError
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from src.config import settings
from src.core.exceptions import AgentError
from src.services.foundry_client import build_credential, build_project_client

if TYPE_CHECKING:
    from azure.ai.projects.aio import AIProjectClient
    from azure.core.credentials_async import AsyncTokenCredential
    from openai.types.responses import Response

logger = logging.getLogger(__name__)

# Errors worth retrying: network blips, timeouts, throttling, and 5xx responses.
TRANSIENT_ERRORS: tuple[type[BaseException], ...] = (
    openai.APIConnectionError,  # includes APITimeoutError
    openai.RateLimitError,
    openai.InternalServerError,
)

_INSTRUCTIONS_HASH_KEY = "instructions_sha256"


def _fingerprint(model: str, instructions: str) -> str:
    return hashlib.sha256(f"{model}\n{instructions}".encode()).hexdigest()


class FoundryAgentService:
    def __init__(
        self,
        *,
        project_client: AIProjectClient | None = None,
        openai_client: openai.AsyncOpenAI | None = None,
        model: str | None = None,
        max_attempts: int = 4,
        retry_max_wait: float = 20.0,
    ) -> None:
        self._project_client = project_client
        self._openai_client = openai_client
        self._credential: AsyncTokenCredential | None = None
        self._owns_clients = project_client is None
        self.model = model or settings.foundry_agent_model
        self.max_attempts = max_attempts
        self.retry_max_wait = retry_max_wait
        # agent name -> fingerprint of the version known to be live in Foundry
        self._registered: dict[str, str] = {}
        self._register_locks: dict[str, asyncio.Lock] = {}

    # ── client management ────────────────────────────────────────────────────

    def _project(self) -> AIProjectClient:
        if self._project_client is None:
            self._credential = build_credential()
            self._project_client = build_project_client(self._credential)
        return self._project_client

    def _openai(self) -> openai.AsyncOpenAI:
        if self._openai_client is None:
            self._openai_client = self._project().get_openai_client()
        return self._openai_client

    async def close(self) -> None:
        """Close clients this service created. Call on app shutdown."""
        if not self._owns_clients:
            return
        for client in (self._openai_client, self._project_client, self._credential):
            if client is not None:
                await client.close()
        self._openai_client = self._project_client = self._credential = None

    # ── agent registration ───────────────────────────────────────────────────

    def get_agent_definition(
        self, name: str, instructions: str, tools: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        return {
            "name": name,
            "model": self.model,
            "instructions": instructions,
            "tools": tools or [],
        }

    async def ensure_agent(self, name: str, instructions: str) -> None:
        """Make sure an agent version with these instructions exists in Foundry.

        Publishes a new version only when the agent is missing or its
        model/instructions changed, so restarts don't pile up versions.
        """
        fingerprint = _fingerprint(self.model, instructions)
        if self._registered.get(name) == fingerprint:
            return

        lock = self._register_locks.setdefault(name, asyncio.Lock())
        async with lock:
            if self._registered.get(name) == fingerprint:
                return

            agents = self._project().agents
            try:
                existing = await agents.get(agent_name=name)
                latest = existing.versions.latest
                live_fingerprint = (latest.metadata or {}).get(_INSTRUCTIONS_HASH_KEY)
            except ResourceNotFoundError:
                live_fingerprint = None

            if live_fingerprint != fingerprint:
                version = await agents.create_version(
                    agent_name=name,
                    definition=PromptAgentDefinition(model=self.model, instructions=instructions),
                    metadata={_INSTRUCTIONS_HASH_KEY: fingerprint},
                )
                logger.info(
                    "foundry_agent_version_created",
                    extra={"agent": name, "version": getattr(version, "version", None)},
                )

            self._registered[name] = fingerprint

    # ── execution ────────────────────────────────────────────────────────────

    async def run_agent(
        self,
        *,
        name: str,
        instructions: str,
        user_input: str,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        payload = {
            "agent_name": name,
            "instructions": instructions,
            "user_input": user_input,
            "context": context,
        }

        try:
            await self.ensure_agent(name, instructions)
            response = await self._execute_agent(payload)
        except Exception as exc:  # noqa: BLE001
            logger.exception("foundry_agent_run_failed", extra={"agent": name})
            raise AgentError(name, f"Foundry agent execution failed: {exc}") from exc

        return {
            "agent": name,
            "status": "completed",
            "request": payload,
            "response": response,
        }

    async def _execute_agent(self, payload: dict[str, Any]) -> dict[str, Any]:
        client = self._openai()
        retrying = AsyncRetrying(
            stop=stop_after_attempt(self.max_attempts),
            wait=wait_exponential_jitter(initial=1, max=self.retry_max_wait),
            retry=retry_if_exception_type(TRANSIENT_ERRORS),
            reraise=True,
        )
        agent_reference = {"name": payload["agent_name"], "type": "agent_reference"}
        async for attempt in retrying:
            with attempt:
                response = await client.responses.create(
                    input=self._build_input(payload),
                    extra_body={"agent_reference": agent_reference},
                )

        return {
            "message": response.output_text,
            "citations": self._extract_citations(response),
            "run_id": response.id,
            "usage": self._extract_usage(response),
        }

    @staticmethod
    def _build_input(payload: dict[str, Any]) -> str:
        context_json = json.dumps(payload["context"], sort_keys=True, default=str)
        return (
            f"{payload['user_input']}\n\n"
            f"Context (JSON):\n{context_json}"
        )

    @staticmethod
    def _extract_citations(response: Response) -> list[dict[str, Any]]:
        citations: list[dict[str, Any]] = []
        for item in getattr(response, "output", None) or []:
            for part in getattr(item, "content", None) or []:
                for annotation in getattr(part, "annotations", None) or []:
                    citations.append(
                        {
                            "type": getattr(annotation, "type", None),
                            "title": getattr(annotation, "title", None),
                            "url": getattr(annotation, "url", None),
                            "file_id": getattr(annotation, "file_id", None),
                        }
                    )
        return citations

    @staticmethod
    def _extract_usage(response: Response) -> dict[str, int] | None:
        usage = getattr(response, "usage", None)
        if usage is None:
            return None
        return {
            "input_tokens": getattr(usage, "input_tokens", 0),
            "output_tokens": getattr(usage, "output_tokens", 0),
            "total_tokens": getattr(usage, "total_tokens", 0),
        }
