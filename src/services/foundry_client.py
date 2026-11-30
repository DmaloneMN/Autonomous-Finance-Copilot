"""Factories for Microsoft Foundry project clients."""
from azure.ai.projects.aio import AIProjectClient
from azure.core.credentials_async import AsyncTokenCredential
from azure.identity.aio import DefaultAzureCredential

from src.config import settings


def build_credential() -> AsyncTokenCredential:
    """Async Entra ID credential (az login locally, managed identity in Azure)."""
    return DefaultAzureCredential()


def build_project_client(credential: AsyncTokenCredential) -> AIProjectClient:
    """Build an async Foundry project client.

    The async client is used because every FastAPI route in this app is ``async``;
    the sync client would block the event loop for the full duration of a model call.
    """
    if not settings.foundry_project_endpoint:
        raise RuntimeError(
            "FOUNDRY_PROJECT_ENDPOINT is not set. Add it to your .env file "
            "(see .env.example) before running agents."
        )
    return AIProjectClient(endpoint=settings.foundry_project_endpoint, credential=credential)
