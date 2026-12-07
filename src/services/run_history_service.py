"""History of analysis runs, kept in the lakehouse as one JSON file per run.

Each record holds who asked, the question, timing, grounding, token cost, the step-by-step
events (so the dev console can replay a run) and the full result. Files are stored at
  history/runs/<YYYY>/<MM>/<DD>/<YYYYmmddTHHMMSS>-<trace_id>.json
so a sorted listing is in time order. The app's identity needs write access to the
container (Storage Blob Data Contributor) for this.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any

from src.lake.storage import LakeStorage

logger = logging.getLogger(__name__)

PREFIX = "history/runs"
SUMMARY_FIELDS = (
    "trace_id", "started_at", "duration_ms", "status", "requested_by", "query",
    "fiscal_period", "grounding", "usage", "summary_preview", "error",
)


class RunHistoryService:
    def __init__(self, storage: LakeStorage | None = None) -> None:
        self.storage = storage or LakeStorage()

    @property
    def configured(self) -> bool:
        return self.storage.configured

    @staticmethod
    def build_record(
        *,
        trace_id: str,
        started_at: datetime,
        duration_ms: int,
        query: str,
        fiscal_period: str,
        requested_by: str | None,
        events: list[dict[str, Any]],
        result: dict[str, Any] | None,
        error: str | None = None,
    ) -> dict[str, Any]:
        executive = (result or {}).get("agent_outputs", {}).get("executive-summary-agent", {})
        metrics = executive.get("metrics", {})
        usage = (result or {}).get("usage", {})
        summary = (result or {}).get("summary") or ""
        return {
            "trace_id": trace_id,
            "started_at": started_at.isoformat(),
            "duration_ms": duration_ms,
            "status": "failed" if error else "completed",
            "requested_by": requested_by,
            "query": query,
            "fiscal_period": fiscal_period,
            "grounding": {
                key: metrics[key]
                for key in ("narrative_confidence", "grounded_figures_pct",
                            "figures_checked", "citations", "unknown_citations")
                if key in metrics
            },
            "usage": {key: usage[key] for key in ("total_tokens", "estimated_cost_usd")
                      if key in usage},
            "summary_preview": " ".join(summary.split())[:240],
            "error": error,
            "events": events,
            "result": result,
        }

    async def save(self, record: dict[str, Any]) -> None:
        """Store a run. Never raises: a history failure must not break the analysis."""
        if not self.configured:
            return
        started = datetime.fromisoformat(record["started_at"])
        path = (
            f"{PREFIX}/{started:%Y/%m/%d}/{started:%Y%m%dT%H%M%S}-{record['trace_id']}.json"
        )
        try:
            await asyncio.to_thread(
                self.storage.write_text, path, json.dumps(record, default=str)
            )
        except Exception:  # noqa: BLE001
            logger.exception("run_history_save_failed", extra={"trace_id": record["trace_id"]})

    async def list(self, limit: int = 20) -> list[dict[str, Any]]:
        """The most recent runs, newest first, without events or full results."""
        paths = await asyncio.to_thread(self.storage.list_files, PREFIX)
        newest = list(reversed(paths))[:limit]
        records = await asyncio.gather(*(self._read(path) for path in newest))
        return [{k: r.get(k) for k in SUMMARY_FIELDS} for r in records if r is not None]

    async def get(self, trace_id: str) -> dict[str, Any] | None:
        paths = await asyncio.to_thread(self.storage.list_files, PREFIX)
        match = next((p for p in paths if p.endswith(f"-{trace_id}.json")), None)
        return await self._read(match) if match else None

    async def _read(self, path: str) -> dict[str, Any] | None:
        try:
            text = await asyncio.to_thread(self.storage.read_text, path)
            record: dict[str, Any] = json.loads(text)
            return record
        except Exception:  # noqa: BLE001
            logger.exception("run_history_read_failed", extra={"path": path})
            return None


def utc_now() -> datetime:
    return datetime.now(UTC)
