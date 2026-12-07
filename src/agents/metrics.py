"""Metrics each specialist reports, computed from the Gold-layer snapshot.

Every function takes the `financial_data` snapshot built by FinanceDataService and returns
an empty dict when no lakehouse data is available, so agents never report made-up numbers.
"""
from __future__ import annotations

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
