"""Bronze → Silver → Gold pipeline for the finance lakehouse.

Bronze  raw source files as Delta tables, unchanged (plus an ingestion timestamp)
Silver  typed, cleaned, converted to USD, enriched with vendor master data
Gold    analysis-ready tables the agents read:
          budget_vs_actual   budget vs actual by fiscal period, cost center and budget type
          vendor_spend       spend by fiscal period and vendor, with contract details
          policy_exceptions  rule-based findings checked against the policy thresholds

Transformations are pure pandas functions so they can be tested without storage.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from src.lake import policy_rules as rules
from src.lake.storage import LakeStorage

DATASETS_DIR = Path(__file__).resolve().parents[2] / "samples" / "datasets"

SOURCES = {
    "finance_transactions": "finance_transactions.csv",
    "vendor_master": "vendor_master.csv",
    "budget_plan": "budget_plan.csv",
    "fx_rates": "fx_rates.csv",
}

# Budget types: capital equipment (GL 1500) is tracked against the capital budget.
CAPITAL_GL_ACCOUNTS = {"1500"}


def fiscal_period(dates: pd.Series) -> pd.Series:
    return dates.dt.year.astype(str) + "-Q" + dates.dt.quarter.astype(str)


def _terms_days(terms: pd.Series) -> pd.Series:
    return pd.to_numeric(terms.str.extract(r"(\d+)")[0], errors="coerce")


# ── Bronze ───────────────────────────────────────────────────────────────────


def read_sources(datasets_dir: Path = DATASETS_DIR) -> dict[str, pd.DataFrame]:
    loaded_at = datetime.now(UTC).isoformat()
    frames: dict[str, pd.DataFrame] = {}
    for table, filename in SOURCES.items():
        frame = pd.read_csv(datasets_dir / filename, dtype=str, keep_default_na=False)
        frame["_ingested_at"] = loaded_at
        frame["_source_file"] = filename
        frames[table] = frame
    return frames


# ── Silver ───────────────────────────────────────────────────────────────────


def silver_vendors(vendors: pd.DataFrame) -> pd.DataFrame:
    out = vendors.drop(columns=["_ingested_at", "_source_file"], errors="ignore").copy()
    out["contract_start"] = pd.to_datetime(out["contract_start"])
    out["contract_end"] = pd.to_datetime(out["contract_end"])
    out["annual_spend_usd"] = pd.to_numeric(out["annual_spend_usd"])
    out["payment_terms_days"] = _terms_days(out["payment_terms"])
    return out


def silver_transactions(
    transactions: pd.DataFrame, vendors: pd.DataFrame, fx_rates: pd.DataFrame
) -> pd.DataFrame:
    tx = transactions.drop(columns=["_ingested_at", "_source_file"], errors="ignore").copy()
    tx["date"] = pd.to_datetime(tx["date"])
    tx["amount"] = pd.to_numeric(tx["amount"])
    tx["fiscal_period"] = fiscal_period(tx["date"])
    tx["budget_type"] = tx["gl_account"].map(
        lambda gl: "capital" if gl in CAPITAL_GL_ACCOUNTS else "operating"
    )

    fx = fx_rates[["fiscal_period", "currency", "usd_rate"]].copy()
    fx["usd_rate"] = pd.to_numeric(fx["usd_rate"])
    tx = tx.merge(fx, on=["fiscal_period", "currency"], how="left")
    missing_fx = tx["usd_rate"].isna()
    if missing_fx.any():
        pairs = tx.loc[missing_fx, ["fiscal_period", "currency"]].drop_duplicates()
        raise ValueError(f"Missing FX rates for: {pairs.to_dict('records')}")
    tx["amount_usd"] = (tx["amount"] * tx["usd_rate"]).round(2)

    vendor_cols = silver_vendors(vendors)[
        ["vendor_name", "vendor_id", "payment_terms", "payment_terms_days",
         "contract_end", "status"]
    ].rename(columns={"status": "vendor_status"})
    tx = tx.merge(vendor_cols, on="vendor_name", how="left")
    tx["in_vendor_master"] = tx["vendor_id"].notna()
    tx["required_approver"] = tx["amount_usd"].map(rules.required_approver)
    return tx.sort_values("date").reset_index(drop=True)


def silver_budget(budget: pd.DataFrame) -> pd.DataFrame:
    out = budget.drop(columns=["_ingested_at", "_source_file"], errors="ignore").copy()
    out["budget_usd"] = pd.to_numeric(out["budget_usd"])
    return out


# ── Gold ─────────────────────────────────────────────────────────────────────


def gold_budget_vs_actual(tx: pd.DataFrame, budget: pd.DataFrame) -> pd.DataFrame:
    actual = (
        tx.groupby(["fiscal_period", "cost_center", "budget_type"], as_index=False)
        .agg(actual_usd=("amount_usd", "sum"), transactions=("transaction_id", "count"))
    )
    out = budget.merge(actual, on=["fiscal_period", "cost_center", "budget_type"], how="outer")
    out["budget_usd"] = out["budget_usd"].fillna(0.0)
    out["actual_usd"] = out["actual_usd"].fillna(0.0).round(2)
    out["transactions"] = out["transactions"].fillna(0).astype(int)
    out["cost_center_name"] = out["cost_center_name"].fillna("")
    out["owner"] = out["owner"].fillna("")
    out["variance_usd"] = (out["actual_usd"] - out["budget_usd"]).round(2)
    out["variance_pct"] = (
        (out["variance_usd"] / out["budget_usd"].where(out["budget_usd"] != 0)) * 100
    ).round(1)
    unfavourable = out["variance_usd"] > 0
    out["material"] = (
        out["variance_pct"].abs().gt(rules.MATERIAL_VARIANCE_PCT)
        & out["variance_usd"].abs().gt(rules.MATERIAL_VARIANCE_USD)
    ) | (out["budget_usd"].eq(0) & out["actual_usd"].gt(rules.MATERIAL_VARIANCE_USD))
    out["escalate_to_cfo"] = unfavourable & (
        out["variance_pct"].gt(rules.ESCALATION_VARIANCE_PCT) | out["budget_usd"].eq(0)
    )
    return out.sort_values(["fiscal_period", "variance_pct"], ascending=[True, False]).reset_index(
        drop=True
    )


def gold_vendor_spend(tx: pd.DataFrame, vendors: pd.DataFrame) -> pd.DataFrame:
    spend = (
        tx.groupby(["fiscal_period", "vendor_name"], as_index=False)
        .agg(
            spend_usd=("amount_usd", "sum"),
            transactions=("transaction_id", "count"),
            category=("category", "first"),
            currency=("currency", "first"),
        )
    )
    period_total = spend.groupby("fiscal_period")["spend_usd"].transform("sum")
    spend["share_of_period_pct"] = (spend["spend_usd"] / period_total * 100).round(1)
    spend["spend_usd"] = spend["spend_usd"].round(2)

    master = silver_vendors(vendors)
    total_annual = master["annual_spend_usd"].sum()
    master["share_of_annual_pct"] = (master["annual_spend_usd"] / total_annual * 100).round(1)
    spend = spend.merge(
        master[["vendor_name", "vendor_id", "status", "payment_terms", "contract_end",
                "annual_spend_usd", "share_of_annual_pct"]],
        on="vendor_name",
        how="left",
    )
    spend["in_vendor_master"] = spend["vendor_id"].notna()
    spend["contract_end"] = spend["contract_end"].dt.strftime("%Y-%m-%d")
    return spend.sort_values(["fiscal_period", "spend_usd"], ascending=[True, False]).reset_index(
        drop=True
    )


def gold_policy_exceptions(
    tx: pd.DataFrame, vendors: pd.DataFrame, budget_vs_actual: pd.DataFrame
) -> pd.DataFrame:
    findings: list[dict[str, object]] = []

    def add(period: str, rule: str, subject: str, detail: str, severity: str) -> None:
        findings.append(
            {"fiscal_period": period, "rule": rule, "subject": subject, "detail": detail,
             "severity": severity, "policy": rules.RULE_CITATIONS[rule]}
        )

    for row in budget_vs_actual.itertuples():
        label = f"{row.cost_center} {row.budget_type}"
        pct = "n/a (no budget)" if pd.isna(row.variance_pct) else f"{row.variance_pct:+.1f}%"
        if row.escalate_to_cfo:
            add(row.fiscal_period, "variance_escalation", label,
                f"Actual {row.actual_usd:,.0f} vs budget {row.budget_usd:,.0f} USD "
                f"({pct}, {row.variance_usd:+,.0f} USD); above the "
                f"{rules.ESCALATION_VARIANCE_PCT:.0f}% escalation threshold.",
                "high")
        elif row.material:
            add(row.fiscal_period, "material_variance", label,
                f"Actual {row.actual_usd:,.0f} vs budget {row.budget_usd:,.0f} USD "
                f"({pct}, {row.variance_usd:+,.0f} USD); explanation required.",
                "medium")

    for row in tx.itertuples():
        if row.amount_usd >= rules.APPROVAL_TIERS[1][0]:
            add(row.fiscal_period, "approval_authority", row.transaction_id,
                f"{row.vendor_name} {row.amount_usd:,.0f} USD approved by {row.approved_by}; "
                f"policy requires {row.required_approver}. Confirm approver authority.",
                "medium")
        if not row.in_vendor_master:
            add(row.fiscal_period, "vendor_not_in_master", row.transaction_id,
                f"Paid {row.vendor_name} {row.amount_usd:,.0f} USD, but the vendor has no "
                "vendor master record (contract, terms, status unknown).",
                "low")
        elif pd.notna(row.contract_end):
            days_after = (row.date - row.contract_end).days
            if days_after > rules.EXPIRED_CONTRACT_GRACE_DAYS:
                add(row.fiscal_period, "expired_contract_payment", row.transaction_id,
                    f"Paid {row.vendor_name} {days_after} days after the contract ended "
                    f"({row.contract_end:%Y-%m-%d}).",
                    "high")

    master = silver_vendors(vendors)
    total_annual = master["annual_spend_usd"].sum()
    periods = sorted(tx["fiscal_period"].unique())
    for period in periods:
        period_end = pd.Period(period.replace("-", ""), freq="Q").end_time.normalize()
        for row in master.itertuples():
            share = row.annual_spend_usd / total_annual * 100
            if share > rules.VENDOR_CONCENTRATION_PCT:
                add(period, "vendor_concentration", row.vendor_name,
                    f"{share:.1f}% of annual third-party spend "
                    f"(limit {rules.VENDOR_CONCENTRATION_PCT:.0f}%).",
                    "medium")
            terms = row.payment_terms_days
            if pd.notna(terms) and terms < rules.STANDARD_PAYMENT_TERMS_DAYS:
                add(period, "short_payment_terms", row.vendor_name,
                    f"Payment terms {row.payment_terms} are shorter than "
                    f"NET-{rules.STANDARD_PAYMENT_TERMS_DAYS}; Treasury approval required.",
                    "low")
            if row.currency != "USD" and row.annual_spend_usd > rules.FX_EXPOSURE_REVIEW_USD:
                add(period, "fx_exposure", row.vendor_name,
                    f"Bills in {row.currency}; annual spend {row.annual_spend_usd:,.0f} USD "
                    "equivalent exceeds the hedging review threshold.",
                    "low")
            if row.status == "expired" and row.contract_end <= period_end:
                add(period, "expired_contract", row.vendor_name,
                    _expired_contract_detail(tx, period, row.vendor_name, row.contract_end),
                    "medium")

    columns = ["fiscal_period", "rule", "subject", "detail", "severity", "policy"]
    out = pd.DataFrame(findings, columns=columns)
    severity_rank = out["severity"].map({"high": 0, "medium": 1, "low": 2})
    return (
        out.assign(_rank=severity_rank)
        .sort_values(["fiscal_period", "_rank", "rule", "subject"])
        .drop(columns="_rank")
        .reset_index(drop=True)
    )


def _expired_contract_detail(
    tx: pd.DataFrame, period: str, vendor_name: str, contract_end: pd.Timestamp
) -> str:
    """Say plainly whether any payment fell after expiry, so nothing is overstated."""
    grace_end = contract_end + pd.Timedelta(days=rules.EXPIRED_CONTRACT_GRACE_DAYS)
    payments = tx[(tx["vendor_name"] == vendor_name) & (tx["fiscal_period"] == period)]
    after_expiry = payments[payments["date"] > contract_end]
    base = f"Contract ended {contract_end:%Y-%m-%d} with no renewal on record. "
    if after_expiry.empty:
        last = (
            f"last payment {payments['date'].max():%Y-%m-%d}" if not payments.empty
            else "no payments"
        )
        return (
            base + f"No payments after expiry in {period} ({last}). Any new spend after "
            f"{grace_end:%Y-%m-%d} (end of the {rules.EXPIRED_CONTRACT_GRACE_DAYS}-day grace "
            "period) would be a policy exception; renew or replace the contract."
        )
    dates = ", ".join(f"{d:%Y-%m-%d}" for d in after_expiry["date"])
    return base + f"Payments after expiry in {period}: {dates}."


# ── Orchestration ────────────────────────────────────────────────────────────


@dataclass
class PipelineResult:
    tables: dict[str, int]  # "zone/table" -> row count


def run_pipeline(storage: LakeStorage, datasets_dir: Path = DATASETS_DIR) -> PipelineResult:
    counts: dict[str, int] = {}

    def write(frame: pd.DataFrame, zone: str, table: str) -> None:
        storage.write_table(frame, zone, table)
        counts[f"{zone}/{table}"] = len(frame)

    raw = read_sources(datasets_dir)
    for table, frame in raw.items():
        write(frame, "bronze", table)

    vendors = silver_vendors(raw["vendor_master"])
    transactions = silver_transactions(raw["finance_transactions"], raw["vendor_master"],
                                       raw["fx_rates"])
    budget = silver_budget(raw["budget_plan"])
    write(transactions, "silver", "transactions")
    write(vendors, "silver", "vendors")
    write(budget, "silver", "budget_plan")

    bva = gold_budget_vs_actual(transactions, budget)
    write(bva, "gold", "budget_vs_actual")
    write(gold_vendor_spend(transactions, raw["vendor_master"]), "gold", "vendor_spend")
    write(gold_policy_exceptions(transactions, raw["vendor_master"], bva), "gold",
          "policy_exceptions")
    return PipelineResult(tables=counts)
