"""Azure AI Search service for finance knowledge retrieval.

Signs in with the app's managed identity (DefaultAzureCredential) by default, so no API
key is needed. The identity needs the "Search Index Data Reader" role on the search
service. AZURE_SEARCH_API_KEY is still honoured for local experiments.
"""
from __future__ import annotations

import logging
from typing import Any

from azure.core.credentials import AzureKeyCredential
from azure.search.documents.aio import SearchClient

from src.config import settings

logger = logging.getLogger(__name__)

KNOWLEDGE_FIELDS = ["id", "title", "content", "category", "source"]
MAX_CONTENT_CHARS = 1200  # keeps each retrieved passage small in agent prompts


class SearchService:
    def __init__(
        self,
        *,
        endpoint: str | None = None,
        index_name: str | None = None,
        api_key: str | None = None,
        client: SearchClient | None = None,
    ) -> None:
        self.endpoint = endpoint if endpoint is not None else settings.azure_search_endpoint
        self.index_name = index_name or settings.azure_search_index_finance
        self.api_key = api_key if api_key is not None else settings.azure_search_api_key
        self._client: SearchClient | None = client
        self._credential: Any | None = None
        self._owns_client = client is None

    @property
    def configured(self) -> bool:
        return self._client is not None or bool(self.endpoint)

    def _search_client(self) -> SearchClient:
        if self._client is None:
            if not self.endpoint:
                raise RuntimeError("AZURE_SEARCH_ENDPOINT is not set.")
            credential: Any
            if self.api_key:
                credential = AzureKeyCredential(self.api_key)
            else:
                from azure.identity.aio import DefaultAzureCredential

                credential = DefaultAzureCredential()
                self._credential = credential
            self._client = SearchClient(
                endpoint=self.endpoint, index_name=self.index_name, credential=credential
            )
        return self._client

    async def search(
        self, query: str, top: int = 5, category: str | None = None
    ) -> list[dict[str, Any]]:
        """Return the best-matching knowledge passages for a query."""
        client = self._search_client()
        filter_expr = None
        if category:
            escaped = category.replace("'", "''")
            filter_expr = f"category eq '{escaped}'"
        results = await client.search(
            search_text=query, top=top, select=KNOWLEDGE_FIELDS, filter=filter_expr
        )
        documents: list[dict[str, Any]] = []
        async for result in results:
            content = str(result.get("content") or "")
            documents.append(
                {
                    "id": result.get("id"),
                    "title": result.get("title"),
                    "category": result.get("category"),
                    "source": result.get("source"),
                    "content": content[:MAX_CONTENT_CHARS],
                    "score": result.get("@search.score"),
                }
            )
        return documents

    async def close(self) -> None:
        """Close clients this service created. Call on app shutdown."""
        if not self._owns_client:
            return
        for client in (self._client, self._credential):
            if client is not None:
                await client.close()
        self._client = self._credential = None
