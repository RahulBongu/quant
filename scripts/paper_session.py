"""Bounded paper session: public feed -> risk gateway -> simulated fills.

Predeclares the session (instrument, strategy spec hash, cost model, risk
limits, frozen rules) BEFORE running, then writes:
  session_config.json  (predeclared, immutable for the run)
  events.jsonl         (incremental per-bar evidence)
  incident_log.txt     (feed faults, rejections, kill switch)
  daily_report.txt     (always produced, even with no trades)
  session_result.json  (machine-readable outcome)

No exchange credentials, no real orders. Simulated fills only.
Exit codes: 0 completed, 2 public feed unreachable, 3 feed integrity stop.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from quant_lab.backtest.simulator import BASE
from quant_lab.data.aggregation import iter_completed_buckets
from quant_lab.data.live_feed import PollingBarSource, PollingFeedConfig
from quant_lab.monitoring.metrics import daily_report_text, percentiles
from quant_lab.monitoring.paper import OnlineTargetFeed, PaperRuntime, tee_into
from quant_lab.portfolio.ledger import max_drawdown
from quant_lab.risk.gateway import RiskConfig
from quant_lab.strategies.baselines import (
    baseline_specs,
    breakout_targets,
    breakout_v2_targets,
    ema_trend_targets,
    ema_trend_v2_targets,
    mean_reversion_targets,
    mean_reversion_v2_targets,
    v2_specs,
)

ROOT = Path(__file__).resolve().parents[1]
STRATEGIES = {
    "ema_trend": ema_trend_targets,
    "breakout": breakout_targets,
    "mean_reversion": mean_reversion_targets,
    "ema_trend_v2": ema_trend_v2_targets,
    "breakout_v2": breakout_v2_targets,
    "mean_reversion_v2": mean_reversion_v2_targets,
}
SPECS = {**baseline_specs(), **v2_specs()}
TIMEFRAME_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "60m": 60}


def risk_config(instrument: str) -> RiskConfig:
    return RiskConfig(
        max_order_notional=Decimal("10000"),
        max_gross_notional=Decimal("50000"),
        max_per_instrument_notional=Decimal("20000"),
        max_leverage=Decimal("2"),
        daily_loss_limit=Decimal("1000"),
        max_drawdown=Decimal("2000"),
        allowed_instruments=frozenset({instrument}),
        max_staleness_seconds=300.0,
        account_equity=Decimal("100000"),
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=float, default=30.0)
    parser.add_argument("--poll-seconds", type=float, default=60.0)
    parser.add_argument("--instrument", default="BTCUSDT")
    parser.add_argument("--timeframe", choices=sorted(TIMEFRAME_MINUTES), default="1m")
    parser.add_argument("--warmup-bars", type=int, default=300, help="warmup TARGET bars")
    parser.add_argument("--max-idle-polls", type=int, default=5)
    parser.add_argument("--strategy", choices=sorted(STRATEGIES), default="ema_trend")
    parser.add_argument("--out-dir", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = args.out_dir or ROOT / "reports" / "generated" / f"paper-session-{stamp}"
    if out_dir.exists():
        print(f"OUT_DIR_EXISTS: {out_dir}")
        return 1
    out_dir.mkdir(parents=True)

    max_polls = max(0, int(args.minutes * 60 / args.poll_seconds))
    tf_minutes = TIMEFRAME_MINUTES[args.timeframe]
    feed_config = PollingFeedConfig(
        instrument=args.instrument,
        poll_seconds=args.poll_seconds,
        max_polls=max_polls,
        warmup_bars=args.warmup_bars * tf_minutes,  # source (1m) bars for target warmup count
        max_idle_polls=args.max_idle_polls,
    )
    source = PollingBarSource(config=feed_config)
    spec = SPECS[args.strategy]
    rc = risk_config(args.instrument)
    config = {
        "mode": "PAPER (simulated fills; public market data; no live orders)",
        "created_at": datetime.now(UTC).isoformat(),
        "rules_frozen": True,
        "instrument": args.instrument,
        "interval": feed_config.interval,
        "timeframe": args.timeframe,
        "source_interval": "1m (aggregated online to timeframe; complete buckets only)",
        "funding_applied_in_paper": False,
        "evaluation_window_minutes": args.minutes,
        "poll_seconds": args.poll_seconds,
        "max_polls": max_polls,
        "warmup_bars": args.warmup_bars,
        "max_idle_polls": args.max_idle_polls,
        "strategy": {"name": spec.name, "version": spec.version, "spec_hash": spec.spec_hash},
        "cost_model": {
            "name": BASE.name,
            "taker_fee_rate": str(BASE.taker_fee_rate),
            "spread_bps": str(BASE.spread_bps),
            "slippage_bps": str(BASE.slippage_bps),
            "funding_rate_per_interval": str(BASE.funding_rate_per_interval),
            "funding_interval_bars": BASE.funding_interval_bars,
        },
        "risk_config": {
            "max_order_notional": str(rc.max_order_notional),
            "max_gross_notional": str(rc.max_gross_notional),
            "max_per_instrument_notional": str(rc.max_per_instrument_notional),
            "max_leverage": str(rc.max_leverage),
            "daily_loss_limit": str(rc.daily_loss_limit),
            "max_drawdown": str(rc.max_drawdown),
            "max_staleness_seconds": rc.max_staleness_seconds,
        },
        "live_trading": "DISABLED",
    }
    (out_dir / "session_config.json").write_text(json.dumps(config, indent=2))

    runtime = PaperRuntime(rc, costs=BASE, base_quantity=Decimal("0.05"))
    target_feed = OnlineTargetFeed(
        args.warmup_bars, lambda bars: STRATEGIES[args.strategy](bars)[-1]
    )
    report = None
    exit_code = 0
    events = (out_dir / "events.jsonl").open("w", encoding="utf-8")

    def logged(stream):
        for bar in stream:
            events.write(
                json.dumps(
                    {
                        "ts": bar.ts.isoformat(),
                        "close": str(bar.close),
                        "target": target_feed.targets[-1],
                    }
                )
                + "\n"
            )
            events.flush()
            yield bar

    try:
        stream = (
            source
            if tf_minutes == 1
            else iter_completed_buckets(source, source_minutes=1, target_minutes=tf_minutes)
        )
        report = runtime.run(
            logged(tee_into(stream, target_feed)), target_feed, instrument=args.instrument
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"FETCH_FAIL: {exc}")
        exit_code = 2
    finally:
        events.close()
        if report is not None and report.stopped_on_fault:
            exit_code = 3
        fetches = len(source.poll_latencies)
        latency = percentiles(source.poll_latencies)
        equity = [v for _, v in runtime.ledger.equity_curve]
        start_equity = Decimal("100000")
        summary = {
            "session_config": str(out_dir / "session_config.json"),
            "mode": "PAPER (simulated fills)",
            "exit_code": exit_code,
            "fetches": fetches,
            "polls": max(0, fetches - 1),  # first fetch is warmup history
            "bars_received": len(target_feed.bars),
            "feed_latency_s": latency,
            "feed_incidents": source.incidents,
            "report": report.to_dict() if report else None,
            "equity_points": len(equity),
            "max_drawdown": str(max_drawdown(equity)),
            "max_drawdown_pct": (
                str(max_drawdown(equity) / start_equity) if start_equity else "0"
            ),
            "daily_pnl": {k: str(v) for k, v in runtime.ledger.daily_pnl().items()},
            "live_trading": "DISABLED",
        }
        (out_dir / "session_result.json").write_text(json.dumps(summary, indent=2))
        incidents = list(source.incidents)
        if report:
            incidents.extend(report.incidents)
            incidents.extend(report.rejection_reasons)
        (out_dir / "incident_log.txt").write_text(
            "\n".join(incidents) if incidents else "no incidents recorded\n",
            encoding="utf-8",
        )
        (out_dir / "daily_report.txt").write_text(
            daily_report_text(
                {
                    "mode": summary["mode"],
                    "polls": summary["polls"],
                    "bars": summary["bars_received"],
                    "fills": report.fills if report else 0,
                    "rejected_intents": report.rejected_intents if report else 0,
                    "realized_pnl": summary["report"]["realized_pnl"] if report else "0",
                    "fees": summary["report"]["total_fees"] if report else "0",
                    "funding": summary["report"]["total_funding"] if report else "0",
                    "final_equity": summary["report"]["final_equity"] if report else "0",
                    "max_drawdown": summary["max_drawdown"],
                    "max_drawdown_pct": summary["max_drawdown_pct"],
                    "latency_p50_s": latency["p50"],
                    "latency_p95_s": latency["p95"],
                    "latency_p99_s": latency["p99"],
                    "incidents": len(incidents),
                    "live_trading": "DISABLED (no real orders)",
                }
            ),
            encoding="utf-8",
        )
    if report is not None and report.stopped_on_fault:
        exit_code = 3
    print(f"SESSION_DIR: {out_dir}")
    print((out_dir / "daily_report.txt").read_text())
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
