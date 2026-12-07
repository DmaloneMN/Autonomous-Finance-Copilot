"""Tests for the lakehouse pipeline, storage, Gold-layer data service and agent metrics."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from azure.core.credentials import AccessToken

from src.agents import metrics
from src.agents.orchestrator import OrchestratorAgent
from src.lake import pipeline
from src.lake.loader import main as loader_main
from src.lake.storage import LakeStorage
from src.services.finance_data_service import FinanceDataService
from tests.unit.test_foundry_agent_service import _service


@pytest.fixture(scope="module")
def lake(tmp_path_factory: pytest.TempPathFactory) -> LakeStorage:
    storage = LakeStorage(account_name="", local_path=tmp_path_factory.mktemp("lake"))
    pipeline.run_pipeline(storage)
    return storage


@pytest.fixture(scope="module")
def silver() -> dict[str, Any]:
    raw = pipeline.read_sources()
    tx = pipeline.silver_transactions(
        raw["finance_transactions"], raw["vendor_master"], raw["fx_rates"]
    )
    budget = pipeline.silver_budget(raw["budget_plan"])
    return {"raw": raw, "tx": tx, "budget": budget}


# ── pipeline transformations (real sample data) ──────────────────────────────


def test_silver_converts_eur_to_usd(silver: dict[str, Any]) -> None:
    accenture = silver["tx"].set_index("transaction_id").loc["TXN-020"]
    assert accenture["currency"] == "EUR"
    assert accenture["amount_usd"] == pytest.approx(42_000 * 1.09)
    assert accenture["fiscal_period"] == "2024-Q1"
    assert accenture["required_approver"] == "VP Finance"


def test_silver_rejects_missing_fx_rate(silver: dict[str, Any]) -> None:
    raw = silver["raw"]
    fx = raw["fx_rates"][raw["fx_rates"]["currency"] != "EUR"]
    with pytest.raises(ValueError, match="Missing FX rates"):
        pipeline.silver_transactions(raw["finance_transactions"], raw["vendor_master"], fx)


def test_gold_budget_vs_actual(silver: dict[str, Any]) -> None:
    bva = pipeline.gold_budget_vs_actual(silver["tx"], silver["budget"]).set_index(
        ["cost_center", "budget_type"]
    )
    exec_office = bva.loc[("EXEC-008", "operating")]
    assert exec_office["actual_usd"] == pytest.approx(45_780)
    assert exec_office["variance_pct"] == pytest.approx(52.6)
    assert exec_office["material"] and exec_office["escalate_to_cfo"]

    # Above 25% but under USD 10,000: escalated, yet not "material" (policy needs both).
    engineering = bva.loc[("ENGG-004", "operating")]
    assert engineering["escalate_to_cfo"] and not engineering["material"]

    # Capital spend is compared with the capital budget, not operating.
    assert bva.loc[("IT-001", "capital")]["actual_usd"] == pytest.approx(50_100)
    assert bva.loc[("IT-001", "operating")]["variance_usd"] == pytest.approx(-2_700)
    assert int(bva["escalate_to_cfo"].sum()) == 4


def test_gold_policy_exceptions(silver: dict[str, Any]) -> None:
    bva = pipeline.gold_budget_vs_actual(silver["tx"], silver["budget"])
    exc = pipeline.gold_policy_exceptions(silver["tx"], silver["raw"]["vendor_master"], bva)
    by_rule = exc.groupby("rule")["subject"].apply(set).to_dict()

    assert by_rule["vendor_concentration"] == {"Accenture"}
    assert by_rule["expired_contract"] == {"WeWork"}
    assert by_rule["short_payment_terms"] == {"WeWork"}
    assert by_rule["approval_authority"] == {"TXN-006", "TXN-010", "TXN-020"}
    assert len(by_rule["vendor_not_in_master"]) == 10
    assert "expired_contract_payment" not in by_rule  # WeWork was paid before expiry
    assert exc.iloc[0]["severity"] == "high"  # sorted by severity


# ── storage ───────────────────────────────────────────────────────────────────


def test_local_round_trip(lake: LakeStorage) -> None:
    for zone, table in [("bronze", "budget_plan"), ("silver", "transactions"),
                        ("gold", "policy_exceptions")]:
        assert not lake.read_table(zone, table).empty


def test_adls_uri_and_token_options() -> None:
    class FakeCredential:
        def __init__(self) -> None:
            self.calls = 0

        def get_token(self, *scopes: str, **_: Any) -> AccessToken:
            self.calls += 1
            assert scopes == ("https://storage.azure.com/.default",)
            return AccessToken(f"token-{self.calls}", int(time.time()) + 3600)

    credential = FakeCredential()
    storage = LakeStorage(
        account_name="stafcdev", container="lake", local_path="", credential=credential  # type: ignore[arg-type]
    )
    assert storage.table_uri("gold", "vendor_spend") == (
        "abfss://lake@stafcdev.dfs.core.windows.net/gold/vendor_spend"
    )
    options = storage._storage_options()
    assert options == {"account_name": "stafcdev", "bearer_token": "token-1"}
    storage._storage_options()
    assert credential.calls == 1  # token reused until close to expiry


def test_unknown_zone_rejected(lake: LakeStorage) -> None:
    with pytest.raises(ValueError):
        lake.table_uri("platinum", "x")


def test_loader_local(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert loader_main(["--local", str(tmp_path / "lake")]) == 0
    out = capsys.readouterr().out
    assert "gold/budget_vs_actual" in out and "Lakehouse is ready." in out


# ── finance data service ─────────────────────────────────────────────────────


async def test_snapshot_is_json_ready(lake: LakeStorage) -> None:
    snapshot = await FinanceDataService(lake, cache_seconds=60).snapshot("2024-Q1")
    json.dumps(snapshot)  # no numpy types or NaN left
    assert snapshot["data_available"]
    assert snapshot["totals"]["budget_usd"] == pytest.approx(211_000)
    assert snapshot["totals"]["actual_usd"] == pytest.approx(257_520)
    assert snapshot["exception_counts"]["high"] == 4
    vendors = {row["vendor_name"] for row in snapshot["vendor_spend"]}
    assert {"Accenture", "Staples"} <= vendors  # top spend plus flagged vendors


async def test_snapshot_for_missing_period(lake: LakeStorage) -> None:
    snapshot = await FinanceDataService(lake).snapshot("2026-Q1")
    assert snapshot == {
        "fiscal_period": "2026-Q1",
        "data_available": False,
        "available_periods": ["2024-Q1"],
        "note": "No lakehouse data for this fiscal period.",
    }


# ── metrics and orchestration ────────────────────────────────────────────────


async def test_metrics_from_snapshot(lake: LakeStorage) -> None:
    snapshot = await FinanceDataService(lake).snapshot("2024-Q1")
    assert metrics.variance(snapshot) == {
        "top_variance_pct": 52.6, "material_variances": 3, "cfo_escalations": 4
    }
    assert metrics.budget(snapshot)["budget_consumed_pct"] == pytest.approx(122.0)
    assert metrics.vendor(snapshot)["high_risk_vendors"] == 4
    assert metrics.anomaly(snapshot)["anomalies_detected"] == 9
    assert metrics.forecast(snapshot)["run_rate_annual_spend_usd"] == pytest.approx(1_030_080)


def test_metrics_empty_without_data() -> None:
    for fn in (metrics.variance, metrics.budget, metrics.forecast, metrics.vendor,
               metrics.anomaly):
        assert fn(None) == {}
        assert fn({"data_available": False}) == {}


async def test_orchestrator_gives_agents_real_figures(lake: LakeStorage) -> None:
    foundry, _, responses = _service()
    orchestrator = OrchestratorAgent(
        foundry_service=foundry, finance_data=FinanceDataService(lake)
    )
    result = await orchestrator.analyze(query="Q1 review", fiscal_period="2024-Q1", inputs={})

    assert all("EXEC-008" in call["input"] for call in responses.calls)
    assert result["financial_data"]["source"] == "lakehouse"
    assert result["financial_data"]["totals"]["actual_usd"] == pytest.approx(257_520)
    variance_out = result["agent_outputs"]["variance-analysis-agent"]
    assert variance_out["metrics"]["top_variance_pct"] == 52.6
    assert variance_out["summary"] == "Spend is 4% over budget."  # the model's reply


async def test_orchestrator_continues_when_lake_fails(tmp_path: Path) -> None:
    foundry, _, responses = _service()
    broken = FinanceDataService(LakeStorage(account_name="", local_path=tmp_path / "empty"))
    result = await OrchestratorAgent(foundry_service=foundry, finance_data=broken).analyze(
        query="q", fiscal_period="2024-Q1", inputs={}
    )
    assert result["financial_data"] == {"source": None, "data_available": False}
    assert len(responses.calls) == 7
