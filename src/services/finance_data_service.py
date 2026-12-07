"""Gold-layer finance data for the agents.

Reads the Gold Delta tables (budget_vs_actual, vendor_spend, policy_exceptions) and returns a
compact, JSON-ready snapshot for one fiscal period. The orchestrator passes it to every agent
as `financial_data`, alongside the policy passages from Search, so answers cite real figures.

Tables are cached for LAKE_CACHE_SECONDS (default 5 minutes); re-run the lake loader and the
app picks up new data after the cache expires.
"""
from __future__ import annotations

import asyncio
import math
import time
from typing import Any

import pandas as pd

from src.config import settings
from src.lake.storage import LakeStorage

GOLD_TABLES = ("budget_vs_actual", "vendor_spend", "policy_exceptions")
TOP_VENDORS = 10


def _plain(value: object) -> object:
    """Convert numpy/pandas scalars to plain Python values; NaN/NaT become None."""
    if value is None or value is pd.NaT:
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _records(frame: pd.DataFrame, columns: list[str]) -> list[dict[str, Any]]:
    return [
        {key: _plain(value) for key, value in row.items()}
        for row in frame[columns].to_dict("records")
    ]


class FinanceDataService:
    def __init__(
        self, storage: LakeStorage | None = None, cache_seconds: int | None = None
    ) -> None:
        self.storage = storage or LakeStorage()
        self.cache_seconds = (
            settings.lake_cache_seconds if cache_seconds is None else cache_seconds
        )
        self._cache: dict[str, pd.DataFrame] | None = None
        self._cached_at = 0.0
        self._lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return self.storage.configured

    async def _tables(self) -> dict[str, pd.DataFrame]:
        async with self._lock:
            fresh = time.monotonic() - self._cached_at < self.cache_seconds
            if self._cache is None or not fresh:
                self._cache = await asyncio.to_thread(self._read_all)
                self._cached_at = time.monotonic()
            return self._cache

    def _read_all(self) -> dict[str, pd.DataFrame]:
        return {name: self.storage.read_table("gold", name) for name in GOLD_TABLES}

    async def available_periods(self) -> list[str]:
        tables = await self._tables()
        return sorted(tables["budget_vs_actual"]["fiscal_period"].dropna().unique().tolist())

    async def snapshot(self, fiscal_period: str) -> dict[str, Any]:
        """Figures for one fiscal period, sized to fit comfortably in an agent prompt."""
        tables = await self._tables()
        bva = tables["budget_vs_actual"]
        bva = bva[bva["fiscal_period"] == fiscal_period]
        if bva.empty:
            return {
                "fiscal_period": fiscal_period,
                "data_available": False,
                "available_periods": await self.available_periods(),
                "note": "No lakehouse data for this fiscal period.",
            }

        vendors = tables["vendor_spend"]
        vendors = vendors[vendors["fiscal_period"] == fiscal_period]
        flagged = vendors[~vendors["in_vendor_master"] | (vendors["status"] == "expired")]
        top_vendors = pd.concat([vendors.head(TOP_VENDORS), flagged]).drop_duplicates(
            subset="vendor_name"
        )
        exceptions = tables["policy_exceptions"]
        exceptions = exceptions[exceptions["fiscal_period"] == fiscal_period]

        total_budget = float(bva["budget_usd"].sum())
        total_actual = float(bva["actual_usd"].sum())
        return {
            "fiscal_period": fiscal_period,
            "data_available": True,
            "currency": "USD",
            "totals": {
                "budget_usd": round(total_budget, 2),
                "actual_usd": round(total_actual, 2),
                "variance_usd": round(total_actual - total_budget, 2),
                "variance_pct": round((total_actual - total_budget) / total_budget * 100, 1)
                if total_budget
                else None,
                "transactions": int(bva["transactions"].sum()),
            },
            "budget_vs_actual": _records(
                bva,
                ["cost_center", "cost_center_name", "budget_type", "owner", "budget_usd",
                 "actual_usd", "variance_usd", "variance_pct", "material", "escalate_to_cfo"],
            ),
            "vendor_spend": _records(
                top_vendors,
                ["vendor_name", "category", "spend_usd", "transactions", "share_of_period_pct",
                 "in_vendor_master", "status", "payment_terms", "contract_end",
                 "share_of_annual_pct"],
            ),
            "vendor_count": int(len(vendors)),
            "policy_exceptions": _records(
                exceptions, ["rule", "subject", "severity", "detail", "policy"]
            ),
            "exception_counts": {
                str(k): int(v) for k, v in exceptions["severity"].value_counts().items()
            },
        }
