"""Metrics each specialist reports, computed from the Gold-layer snapshot.

Every function takes the `financial_data` snapshot built by FinanceDataService and returns
an empty dict when no lakehouse data is available, so agents never report made-up numbers.
"""
from __future__ import annotations

import re
from typing import Any

Snapshot = dict[str, Any] | None
VENDOR_RISK_RULES = {
    "vendor_concentration",
    "expired_contract",
    "expired_contract_payment",
    "short_payment_terms",
    "fx_exposure",
}


def _data(snapshot: Snapshot) -> dict[str, Any] | None:
    """The snapshot if it holds lakehouse data for the period, otherwise None."""
    if snapshot and snapshot.get("data_available"):
        return snapshot
    return None


def variance(raw: Snapshot) -> dict[str, float | int]:
    snapshot = _data(raw)
    if snapshot is None:
        return {}
    rows = snapshot["budget_vs_actual"]
    pcts = [row["variance_pct"] for row in rows if row["variance_pct"] is not None]
    return {
        "top_variance_pct": max(pcts) if pcts else 0.0,
        "material_variances": sum(1 for row in rows if row["material"]),
        "cfo_escalations": sum(1 for row in rows if row["escalate_to_cfo"]),
    }


def budget(raw: Snapshot) -> dict[str, float | int]:
    snapshot = _data(raw)
    if snapshot is None:
        return {}
    totals = snapshot["totals"]
    budget_usd = totals["budget_usd"]
    consumed = totals["actual_usd"] / budget_usd * 100 if budget_usd else 0.0
    over = sum(1 for row in snapshot["budget_vs_actual"] if row["variance_usd"] > 0)
    return {
        "budget_consumed_pct": round(consumed, 1),
        "cost_centers_over_budget": over,
        "total_variance_usd": totals["variance_usd"],
    }


def forecast(raw: Snapshot) -> dict[str, float | int]:
    """Simple quarterly run-rate projection; a placeholder until a forecasting model exists."""
    snapshot = _data(raw)
    if snapshot is None:
        return {}
    totals = snapshot["totals"]
    return {
        "run_rate_annual_spend_usd": round(totals["actual_usd"] * 4, 2),
        "run_rate_vs_annual_budget_usd": round(totals["variance_usd"] * 4, 2),
    }


def vendor(raw: Snapshot) -> dict[str, float | int]:
    snapshot = _data(raw)
    if snapshot is None:
        return {}
    exceptions = snapshot["policy_exceptions"]
    risky = {row["subject"] for row in exceptions if row["rule"] in VENDOR_RISK_RULES}
    not_in_master = sum(1 for row in exceptions if row["rule"] == "vendor_not_in_master")
    shares = [row["share_of_period_pct"] for row in snapshot["vendor_spend"]]
    return {
        "high_risk_vendors": len(risky),
        "payments_without_vendor_record": not_in_master,
        "top_vendor_share_pct": max(shares) if shares else 0.0,
    }


def anomaly(raw: Snapshot) -> dict[str, float | int]:
    snapshot = _data(raw)
    if snapshot is None:
        return {}
    counts = snapshot.get("exception_counts", {})
    return {
        "anomalies_detected": int(counts.get("high", 0)) + int(counts.get("medium", 0)),
        "policy_exceptions_total": int(sum(counts.values())),
    }


# ── grounding check for narrative answers ────────────────────────────────────

# Numbers worth checking: percentages, or amounts of 100 or more. Skips digits inside IDs
# such as EXEC-008, TXN-020 or NET-15, and four-digit years.
_NUMBER = re.compile(r"(?<![\w\-.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(%)?")
_CITATION = re.compile(r"\[([^\[\]]{3,200})\]")


def _known_numbers(value: object, found: set[float]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, int | float):
        found.add(round(abs(float(value)), 2))
    elif isinstance(value, str):
        for match in _NUMBER.finditer(value):
            found.add(round(float(match.group(1).replace(",", "") + (match.group(2) or "")), 2))
    elif isinstance(value, dict):
        for item in value.values():
            _known_numbers(item, found)
    elif isinstance(value, list):
        for item in value:
            _known_numbers(item, found)


def grounding(
    text: str, snapshot: Snapshot, knowledge: list[dict[str, Any]] | None
) -> dict[str, float | int]:
    """How well a narrative sticks to the figures and policies it was given.

    grounded_figures_pct  share of the figures in the text found in the lakehouse snapshot or
                          policy passages (a figure the agent made up lowers it)
    unknown_citations     [bracketed] citations matching neither a Search passage nor the
                          policy named on a lakehouse exception row
    narrative_confidence  grounded share x citation accuracy, 0-1
    """
    known: set[float] = set()
    _known_numbers(snapshot or {}, known)
    _known_numbers([doc.get("content", "") for doc in knowledge or []], known)

    checked = grounded = 0
    for match in _NUMBER.finditer(text):
        value = float(match.group(1).replace(",", "") + (match.group(2) or ""))
        is_pct = bool(match.group(3))
        if not is_pct and (value < 100 or (1900 <= value <= 2100 and "," not in match.group(1))):
            continue
        checked += 1
        tolerance = 0.05 if is_pct else 0.5
        if any(abs(value - k) <= tolerance for k in known):
            grounded += 1

    titles = {str(doc.get("title", "")).strip().lower() for doc in knowledge or []}
    # Exception rows name the passage they come from; citing that title is grounded too.
    titles |= {
        str(row.get("policy", "")).strip().lower()
        for row in (snapshot or {}).get("policy_exceptions", [])
    }
    cited = [c.strip() for c in _CITATION.findall(text)]
    unknown = [c for c in cited if c.lower() not in titles]

    grounded_pct = round(grounded / checked * 100, 1) if checked else 100.0
    citation_accuracy = (len(cited) - len(unknown)) / len(cited) if cited else 1.0
    return {
        "grounded_figures_pct": grounded_pct,
        "figures_checked": checked,
        "citations": len(cited),
        "unknown_citations": len(unknown),
        "narrative_confidence": round(grounded_pct / 100 * citation_accuracy, 2),
    }
