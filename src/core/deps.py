"""Dependency injection helpers for FastAPI."""
from functools import lru_cache

from src.agents.orchestrator import OrchestratorAgent
from src.services.finance_data_service import FinanceDataService
from src.services.foundry_agent_service import FoundryAgentService
from src.services.run_history_service import RunHistoryService
from src.services.search_service import SearchService


@lru_cache
def get_foundry_service() -> FoundryAgentService:
    return FoundryAgentService()


@lru_cache
def get_search_service() -> SearchService:
    return SearchService()


@lru_cache
def get_finance_data_service() -> FinanceDataService:
    return FinanceDataService()


@lru_cache
def get_run_history_service() -> RunHistoryService:
    return RunHistoryService()


@lru_cache
def get_orchestrator() -> OrchestratorAgent:
    return OrchestratorAgent(
        foundry_service=get_foundry_service(),
        search_service=get_search_service(),
        finance_data=get_finance_data_service(),
    )
