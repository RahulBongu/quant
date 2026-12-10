"""Phases 4+6: registry/gates/diagnosis, monitoring, paper runtime faults."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant_lab.data.synthetic import synthetic_bars
from quant_lab.monitoring.metrics import AlertManager, percentiles
from quant_lab.monitoring.paper import PaperRuntime, ReplaySource
from quant_lab.research.diagnose import FailureLabel, classify_outcome, propose_hypothesis
from quant_lab.research.registry import (
    CandidateStatus,
    ExperimentRecord,
    GateCriteria,
    StrategyRegistry,
)
from quant_lab.risk.gateway import RiskConfig
from quant_lab.strategies.baselines import baseline_specs, ema_trend_targets

T0 = datetime(2024, 1, 1, tzinfo=UTC)


def test_spec_hash_stable_and_sensitive():
    a = baseline_specs()["ema_trend"]
    b = baseline_specs()["ema_trend"]
    assert a.spec_hash == b.spec_hash
    from dataclasses import replace

    assert replace(a, version="9.9.9").spec_hash != a.spec_hash


def test_gates_require_holdout_and_pessimistic_run():
    reg = StrategyRegistry()
    key = reg.register(baseline_specs()["ema_trend"])
    good = {
        "validation": {"num_trades": 50, "max_drawdown_pct": 0.05},
        "holdout": {"num_trades": 20, "max_drawdown_pct": 0.08},
    }
    passed, _ = reg.evaluate_gates(good, GateCriteria(), {"base"})
    assert not passed  # pessimistic missing
    passed, reasons = reg.evaluate_gates(good, GateCriteria(), {"base", "pessimistic"})
    assert passed, reasons
    assert reg.promote_to_paper(key, True) == CandidateStatus.PAPER_APPROVED
    with pytest.raises(PermissionError):
        reg.promote_to_live(key, manual_authorization="anything")


def test_failed_experiments_retained(tmp_path):
    reg = StrategyRegistry()
    reg.record_experiment(
        ExperimentRecord(
            experiment_id="exp-1",
            spec_name="ema_trend",
            spec_version="0.1.0",
            spec_hash="abc",
            data_sha256="def",
            params={"fast": 5},
            metrics={"num_trades": 0},
            cost_model="pessimistic",
            hypothesis="test",
        )
    )
    path = tmp_path / "registry.json"
    reg.save_json(path)
    assert not path.with_suffix(".json.tmp").exists()
    loaded = StrategyRegistry.load_json(path)
    assert len(loaded.experiments) == 1
    assert loaded.experiments[0].metrics["num_trades"] == 0


def test_diagnosis_taxonomy():
    assert (
        classify_outcome(data_ok=False, costs_pct_of_gross=0, expectancy=1, sample_trades=5)
        == FailureLabel.DATA_PROBLEM
    )
    assert (
        classify_outcome(data_ok=True, costs_pct_of_gross=0.9, expectancy=-1, sample_trades=5)
        == FailureLabel.EXECUTION_COST
    )
    assert (
        classify_outcome(data_ok=True, costs_pct_of_gross=0.1, expectancy=-1, sample_trades=50)
        == FailureLabel.BAD_SIGNAL
    )
    assert (
        classify_outcome(data_ok=True, costs_pct_of_gross=0.1, expectancy=1, sample_trades=5)
        == FailureLabel.ORDINARY_VARIANCE
    )
    hyp = propose_hypothesis(FailureLabel.BAD_SIGNAL, "validation expectancy negative")
    assert hyp.single_change and hyp.expected_mechanism


def test_latency_percentiles_and_alert_dedup():
    p = percentiles([float(x) for x in range(1, 101)])
    assert p["p50"] == 50 and p["p95"] == 95 and p["p99"] == 99
    mgr = AlertManager(dedup_window=timedelta(minutes=15))
    assert mgr.alert(T0, "stale", "feed stale") is True
    assert mgr.alert(T0 + timedelta(minutes=1), "stale", "feed stale") is False
    assert mgr.alert(T0 + timedelta(minutes=20), "stale", "feed stale") is True

    def boom(key, msg):
        raise RuntimeError("smtp down")

    assert mgr.alert(T0 + timedelta(hours=2), "other", "x", sender=boom) is False
    assert mgr.failures == 1


def paper_config():
    return RiskConfig(
        max_order_notional=Decimal("1000000"),
        max_gross_notional=Decimal("10000000"),
        max_per_instrument_notional=Decimal("5000000"),
        max_leverage=Decimal("10"),
        daily_loss_limit=Decimal("50000"),
        max_drawdown=Decimal("50000"),
        allowed_instruments=frozenset({"BTCUSDT"}),
        max_staleness_seconds=300,
        account_equity=Decimal("100000"),
    )


def test_paper_replay_end_to_end():
    bars = synthetic_bars(200, seed=21, instrument="BTCUSDT")
    targets = ema_trend_targets(bars)
    runtime = PaperRuntime(paper_config())
    report = runtime.run(ReplaySource(bars), targets, instrument="BTCUSDT")
    assert report.mode.startswith("PAPER")
    assert report.fills >= 1
    assert report.rejected_intents == 0


def test_paper_stale_feed_rejects_then_recovers():
    bars = synthetic_bars(30, seed=22, instrument="BTCUSDT")
    targets = [0] * 5 + [1] * 25  # decision first at idx 5 (stale)
    runtime = PaperRuntime(paper_config())
    report = runtime.run(ReplaySource(bars), targets, instrument="BTCUSDT", stale_at={5})
    assert report.rejected_intents >= 1
    assert any("stale" in r for r in report.rejection_reasons)
    assert report.fills >= 1  # fresh bar next minute recovers the intent


def test_paper_disconnect_stops_and_engages_kill_switch():
    bars = synthetic_bars(50, seed=23, instrument="BTCUSDT")
    runtime = PaperRuntime(paper_config())
    report = runtime.run(
        ReplaySource(bars, disconnect_at=10), ema_trend_targets(bars), instrument="BTCUSDT"
    )
    assert report.stopped_on_fault is True
    assert report.incidents
    assert runtime.gateway.kill_switch.engaged
