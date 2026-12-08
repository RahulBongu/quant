"""Live maker paper session: resting limit orders vs the live 1m tape.

Validates the maker simulator's fill assumptions against real public
market data as it arrives. MRv3 decisions on the chosen timeframe
(default 60m; target for the next bucket), executed as resting limit
orders on 1m bars via MakerEngine (MAKER_BASE scenario). Simulated
fills only — no orders, no credentials.

Probe mode (--entry-z below the spec default): deliberately lowered
entry threshold to generate live orders for FILL-MECHANICS measurement.
Probe sessions are instrumentation, never strategy evidence, and are
labelled as such in the frozen config.

Phases: warmup bars (default 168h of 1m history, paginated) replay
through the same causal path; live bars follow. Fills/stats are recorded
per phase so live evidence is never conflated with replay.

Exit codes: 0 completed, 2 feed unreachable before any bar, 3 fault-stop.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
from datetime import UTC, datetime
from pathlib import Path

from quant_lab.backtest.maker import MAKER_BASE, MakerEngine
from quant_lab.data.aggregation import aggregate_bars
from quant_lab.data.live_feed import FeedIntegrityError, PollingBarSource, PollingFeedConfig
from quant_lab.monitoring.metrics import daily_report_text, percentiles
from quant_lab.strategies.baselines import mean_reversion_v3_targets, v3_specs

ROOT = Path(__file__).resolve().parents[1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=float, default=12.0)
    parser.add_argument("--poll-seconds", type=float, default=60.0)
    parser.add_argument("--instrument", default="BTCUSDT")
    parser.add_argument("--decision-minutes", type=int, default=60, choices=[5, 15, 60])
    parser.add_argument("--entry-z", type=float, default=None,
                        help="override MR entry_z (probe mode when set)")
    parser.add_argument("--warmup-hours", type=int, default=168)
    parser.add_argument("--max-idle-polls", type=int, default=5)
    parser.add_argument("--out-dir", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = args.out_dir or ROOT / "reports" / "generated" / f"maker-paper-{stamp}"
    if out_dir.exists():
        print(f"OUT_DIR_EXISTS: {out_dir}")
        return 1
    out_dir.mkdir(parents=True)

    warmup_1m = args.warmup_hours * 60
    max_polls = max(0, int(args.hours * 60 * 60 / args.poll_seconds))
    feed_config = PollingFeedConfig(
        instrument=args.instrument,
        poll_seconds=args.poll_seconds,
        max_polls=max_polls,
        warmup_bars=warmup_1m,
        max_idle_polls=args.max_idle_polls,
    )
    source = PollingBarSource(config=feed_config)
    spec = v3_specs()["mean_reversion_v3"]
    dec_minutes = args.decision_minutes
    target_kwargs = {"entry_z": args.entry_z} if args.entry_z is not None else {}
    effective_params = {**spec.params, **target_kwargs}
    is_probe = args.entry_z is not None
    config = {
        "mode": "PAPER-MAKER (simulated limit fills; public data; no live orders)",
        "session_kind": (
            "fill-probe (lowered entry threshold; instrumentation only, "
            "not strategy evidence)"
            if is_probe
            else "candidate"
        ),
        "created_at": datetime.now(UTC).isoformat(),
        "rules_frozen": True,
        "instrument": args.instrument,
        "decision_timeframe_minutes": dec_minutes,
        "duration_hours": args.hours,
        "warmup_hours": args.warmup_hours,
        "poll_seconds": args.poll_seconds,
        "strategy": {
            "name": spec.name,
            "version": spec.version,
            "spec_hash": spec.spec_hash,
            "params": effective_params,
        },
        "maker_scenario": {
            "name": MAKER_BASE.name,
            "maker_fee_rate": str(MAKER_BASE.maker_fee_rate),
            "touch_fill_fraction": str(MAKER_BASE.touch_fill_fraction),
            "adverse_bps": str(MAKER_BASE.adverse_bps),
            "max_rest_bars": MAKER_BASE.max_rest_bars,
        },
        "risk_gateway": "not applied (simulator-parity fill validation; simulated fills only)",
        "live_trading": "DISABLED",
    }
    (out_dir / "session_config.json").write_text(json.dumps(config, indent=2))

    engine = MakerEngine(costs=MAKER_BASE, instrument=args.instrument)
    events = (out_dir / "events.jsonl").open("w", encoding="utf-8")
    fills_log = (out_dir / "fills.jsonl").open("w", encoding="utf-8")
    decision_bars: list = []
    current_members: list = []
    current_key: int | None = None
    current_target = 0
    received = 0
    fills_seen = 0
    live_snapshot = None
    stopped_on_fault = False
    fault_msg = ""

    def log_fill(fill, phase: str) -> None:
        fills_log.write(
            json.dumps(
                {
                    "ts": fill.ts.isoformat(),
                    "phase": phase,
                    "side": fill.side,
                    "quantity": str(fill.quantity),
                    "price": str(fill.price),
                    "fee": str(fill.fee),
                }
            )
            + "\n"
        )
        fills_log.flush()

    exit_code = 0
    try:
        for bar in source:
            received += 1
            phase = "warmup" if received <= warmup_1m else "live"
            if phase == "live" and live_snapshot is None:
                live_snapshot = {
                    "posted": engine.orders_posted,
                    "fully_filled": engine.orders_fully_filled,
                    "expired": engine.orders_expired,
                    "fills": len(engine.ledger.fills),
                }
            # Bucketizer: complete the previous decision bucket when a new one starts.
            key = int(bar.ts.timestamp()) // (dec_minutes * 60)
            if current_key is None:
                current_key = key
            if key != current_key:
                if len(current_members) == dec_minutes:
                    bucket = aggregate_bars(current_members, 1, dec_minutes)[0]
                    decision_bars.append(bucket)
                    current_target = mean_reversion_v3_targets(
                        decision_bars, **target_kwargs
                    )[-1]
                    events.write(
                        json.dumps(
                            {
                                "type": "decision",
                                "ts": bucket.ts.isoformat(),
                                "close": str(bucket.close),
                                "target": current_target,
                                "phase": phase,
                            }
                        )
                        + "\n"
                    )
                    events.flush()
                current_key = key
                current_members = []
            current_members.append(bar)
            engine.on_bar(bar, current_target)
            while fills_seen < len(engine.ledger.fills):
                log_fill(engine.ledger.fills[fills_seen], phase)
                fills_seen += 1
    except FeedIntegrityError as exc:
        stopped_on_fault = True
        fault_msg = str(exc)
        exit_code = 3
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        fault_msg = str(exc)
        exit_code = 2 if received == 0 else 3
        stopped_on_fault = received > 0
    finally:
        events.close()
        fills_log.close()
        result = engine.result()
        sim = result.sim
        latency = percentiles(source.poll_latencies)
        snap = live_snapshot or {
            "posted": result.orders_posted,
            "fully_filled": result.orders_fully_filled,
            "expired": result.orders_expired,
            "fills": sim.num_fills,
        }
        summary = {
            "session_config": str(out_dir / "session_config.json"),
            "mode": config["mode"],
            "exit_code": exit_code,
            "stopped_on_fault": stopped_on_fault,
            "fault": fault_msg or None,
            "bars_received_1m": received,
            "decision_buckets_completed": len(decision_bars),
            "polls": max(0, len(source.poll_latencies) - 1),
            "feed_latency_s": latency,
            "feed_incidents": source.incidents,
            "totals": {
                "orders_posted": result.orders_posted,
                "orders_fully_filled": result.orders_fully_filled,
                "orders_expired": result.orders_expired,
                "fills": sim.num_fills,
                "quantity_filled": str(result.quantity_filled),
                "total_fees": str(sim.total_fees),
                "realized_pnl": str(sim.realized_pnl),
                "final_equity": str(sim.final_equity),
            },
            "live_phase": {
                "orders_posted": result.orders_posted - snap["posted"],
                "orders_fully_filled": result.orders_fully_filled - snap["fully_filled"],
                "orders_expired": result.orders_expired - snap["expired"],
                "fills": sim.num_fills - snap["fills"],
            },
            "live_trading": "DISABLED",
        }
        (out_dir / "session_result.json").write_text(json.dumps(summary, indent=2))
        incidents = list(source.incidents) + ([f"fault: {fault_msg}"] if fault_msg else [])
        (out_dir / "incident_log.txt").write_text(
            "\n".join(incidents) if incidents else "no incidents recorded\n",
            encoding="utf-8",
        )
        (out_dir / "daily_report.txt").write_text(
            daily_report_text(
                {
                    "mode": config["mode"],
                    "bars_1m": received,
                    "decision_buckets": len(decision_bars),
                    "polls": summary["polls"],
                    "orders_posted": result.orders_posted,
                    "orders_expired": result.orders_expired,
                    "fills": sim.num_fills,
                    "live_fills": summary["live_phase"]["fills"],
                    "fees": str(sim.total_fees),
                    "realized_pnl": str(sim.realized_pnl),
                    "final_equity": str(sim.final_equity),
                    "latency_p50_s": latency["p50"],
                    "latency_p99_s": latency["p99"],
                    "incidents": len(incidents),
                    "live_trading": "DISABLED (no real orders)",
                }
            ),
            encoding="utf-8",
        )
    print(f"SESSION_DIR: {out_dir}")
    print((out_dir / "daily_report.txt").read_text())
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
