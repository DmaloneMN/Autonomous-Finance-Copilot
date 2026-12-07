"""Simple evaluation scorer for orchestrated agent runs."""
from __future__ import annotations

from src.agents.contracts import AgentResult


class EvaluationScorer:
    def score(self, results: list[AgentResult]) -> dict[str, float | int]:
        completeness = len(results)
        # Only agents that measure narrative_confidence (the executive summary's grounding
        # check) count; 0.85 is a neutral default when none do.
        if not results:
            raise ZeroDivisionError("No agent results to score.")
        measured = [
            float(result.metrics["narrative_confidence"])
            for result in results
            if "narrative_confidence" in result.metrics
        ]
        confidence = round(sum(measured) / len(measured), 2) if measured else 0.85
        return {
            "agent_count": completeness,
            "completeness_score": round(completeness / 6, 2),
            "confidence_score": confidence,
        }
