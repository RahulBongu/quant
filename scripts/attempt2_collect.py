"""Attempt #2 forward data collection (fresh, untouched-by-definition).

Appends public Binance 1m bars for BTCUSDT/ETHUSDT/SOLUSDT into an
ISOLATED archive (data/attempt2/) that never touches attempt #1 data.
Raw pages are write-once archived; the normalized CSV + manifest are
rewritten atomically per run; appended bars must be strictly newer
than the archive head (no rewrites, no gaps silently absorbed —
validation failures exit non-zero and write nothing new).

This script performs NO strategy evaluation of any kind. It only
collects data. The attempt-#2 protocol (docs/ATTEMPT2_PROTOCOL.md)
freezes the hypothesis/params/gates before any outcome is inspected,
and reserves the final 14 days of whatever dataset exists at spend
time as the untouched holdout — by rule, never by peeking at dates.

Seed run (`--seed-days 7`, once): imports the most recent (already
observed) 7 days as warmup material at the archive head. Those bars
are NOT holdout material and must never be described as untouched.
Everything collected after the seed is genuinely forward data.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quant_lab.data.binance_public import fetch_bars_range, fetch_klines_page
from quant_lab.data.models import Bar
from quant_lab.data.store import archive_raw, bars_to_csv, build_manifest, csv_to_bars
from quant_lab.data.validation import validate_bars

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data" / "attempt2"
RAW_PAGES = BASE / "raw" / "pages"
STATE_DIR = BASE / "state"
INSTRUMENTS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
STATE_FIELDS = ("bars_csv", "manifest_json", "head_ts", "row_count", "validation_ok")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instruments", default=",".join(INSTRUMENTS))
    parser.add_argument(
        "--seed-days",
        type=int,
        default=0,
        help="first run only: import the last N days (already-observed warmup)",
    )
    parser.add_argument(
        "--lookback-hours",
        type=float,
        default=26.0,
        help="re-fetch tail window each run (overlap de-duplicated; "
        "append-only rule still applies to NEW bars)",
    )
    return parser.parse_args(argv)


def _archiving_fetcher(instrument, interval, limit, start_time_ms, end_time_ms):
    payload = fetch_klines_page(
        instrument,
        interval,
        limit=limit,
        start_time_ms=start_time_ms,
        end_time_ms=end_time_ms,
    )
    page_path = RAW_PAGES / f"binance_{instrument}_{interval}_{start_time_ms}.json"
    try:
        archive_raw(page_path, payload)
    except FileExistsError:
        # Re-fetching an overlapping window legitimately returns a
        # different tail (the still-forming candle). The write-once
        # archive keeps the FIRST fetch; new sealed bars come from
        # subsequent pages. Only the page containing the forming tail
        # can legitimately differ — anything else is a real conflict.
        import json as _json

        rows = _json.loads(payload)
        last_open_ms = int(rows[-1][0]) if rows else 0
        now_ms = int(datetime.now(UTC).timestamp() * 1000)
        if not (last_open_ms >= now_ms - 2 * 60_000):
            raise
    return payload


def load_existing(instrument: str) -> list[Bar]:
    state_path = STATE_DIR / f"{instrument}.json"
    if not state_path.exists():
        return []
    state = json.loads(state_path.read_text(encoding="utf-8"))
    return csv_to_bars((BASE / state["bars_csv"]).read_bytes())


def merge_append(
    existing: list[Bar], fetched: list[Bar], now: datetime | None = None
) -> tuple[list[Bar], int]:
    """Append-only merge: sealed overlap must match, new bars extend tail.

    Returns (merged, n_new). Raises ValueError on any conflict with a
    SEALED bar (different values for a closed candle = archive rewrite,
    refused). The archive HEAD bar (head - 1m .. head) may legitimately
    differ between fetches: a seed fetch captures the still-forming
    candle mid-minute, archiving provisional close/volume that the
    sealed re-fetch corrects (open/high/low identical). Corrections
    apply only to the current head window; once the archive advances
    past a bar it is sealed history and conflicts fail loudly. The
    tolerance is anchored to the archive head, NEVER to the wall
    clock (WSL clock skew makes wall-clock floors unreliable).
    Corrected bars do not count as appended. Callers handle
    n_new==0 (no-op run).
    """
    now = now or datetime.now(UTC)
    forming_floor = now.replace(second=0, microsecond=0) - timedelta(minutes=2)
    if existing:
        head_floor = existing[-1].ts - timedelta(minutes=1)
        forming_floor = head_floor  # head-anchored ONLY (see docstring)
    by_ts = {b.ts: b for b in existing}
    merged = list(existing)
    n_new = 0
    for bar in sorted(fetched, key=lambda b: b.ts):
        prior = by_ts.get(bar.ts)
        if prior is not None:
            if prior == bar:
                continue
            if bar.ts >= forming_floor:
                idx = merged.index(prior)
                merged[idx] = bar
                by_ts[bar.ts] = bar
                continue
            raise ValueError(
                f"attempt2 archive conflict at {bar.ts.isoformat()}: "
                "fetched bar differs from archived bar (refusing rewrite)"
            )
        if merged and bar.ts <= merged[-1].ts:
            raise ValueError(
                f"attempt2 append-only violation at {bar.ts.isoformat()}: "
                "new bar is not beyond archive head"
            )
        merged.append(bar)
        by_ts[bar.ts] = bar
        n_new += 1
    return merged, n_new


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def write_state(instrument: str, bars: list[Bar], validation_ok: bool) -> dict:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    csv_rel = f"{instrument}.csv"
    manifest_rel = f"{instrument}.manifest.json"
    csv_bytes = bars_to_csv(bars)
    _atomic_write(BASE / csv_rel, csv_bytes)
    manifest = build_manifest(
        bars,
        csv_bytes,
        source="binance public api/v3/klines (attempt2 forward collection)",
    )
    _atomic_write(BASE / manifest_rel, manifest.to_json().encode())
    state = {
        "instrument": instrument,
        "bars_csv": csv_rel,
        "manifest_json": manifest_rel,
        "head_ts": bars[-1].ts.isoformat() if bars else None,
        "row_count": len(bars),
        "validation_ok": validation_ok,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    _atomic_write(
        STATE_DIR / f"{instrument}.json",
        json.dumps(state, indent=2, sort_keys=True).encode(),
    )
    return state


def collect_instrument(instrument: str, args: argparse.Namespace) -> dict:
    existing = load_existing(instrument)
    end = datetime.now(UTC).replace(second=0, microsecond=0)
    if existing:
        if args.seed_days:
            raise SystemExit(
                f"SEED_REFUSED: {instrument} archive already seeded "
                f"({len(existing)} bars); --seed-days is a one-time operation"
            )
        start = end - timedelta(hours=args.lookback_hours)
    else:
        if not args.seed_days:
            raise SystemExit(
                f"ARCHIVE_EMPTY: {instrument} has no bars; "
                "run once with --seed-days 7 to seed warmup material"
            )
        start = end - timedelta(days=args.seed_days)
    fetched = fetch_bars_range(
        instrument,
        "1m",
        start,
        end,
        page_limit=1000,
        page_fetcher=_archiving_fetcher,
    )
    merged, n_new = merge_append(existing, fetched, now=end)
    report = validate_bars(merged, timedelta(minutes=1))
    ok = bool(report.to_dict().get("ok"))
    # Even a no-op run refreshes state (head unchanged) — but a failed
    # validation writes nothing and exits loudly via the caller.
    state = write_state(instrument, merged, ok) if ok else None
    return {
        "instrument": instrument,
        "existing": len(existing),
        "fetched": len(fetched),
        "appended": n_new,
        "total": len(merged),
        "validation_ok": ok,
        "validation": report.to_dict(),
        "state": state,
    }


def summarize_window(bars: list[Bar]) -> dict:
    """Descriptive market facts only (no strategy/outcome metrics)."""
    if not bars:
        return {"bars": 0}
    closes = [float(b.close) for b in bars]
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    return {
        "bars": len(bars),
        "start_ts": bars[0].ts.isoformat(),
        "end_ts": bars[-1].ts.isoformat(),
        "close_start": str(bars[0].close),
        "close_end": str(bars[-1].close),
        "total_return_pct": round(100 * (closes[-1] / closes[0] - 1), 4),
        "volatility_1m_pct": round(100 * statistics.pstdev(rets), 4) if rets else 0.0,
    }


def collect_window_summary(instrument: str) -> dict:
    bars = load_existing(instrument)
    return summarize_window(bars)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    instruments = [s.strip() for s in args.instruments.split(",") if s.strip()]
    exit_code = 0
    for instrument in instruments:
        try:
            result = collect_instrument(instrument, args)
        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError) as exc:
            print(f"[{instrument}] COLLECT_FAIL: {exc}")
            exit_code = 2
            continue
        state = result["state"] or {}
        print(
            f"[{instrument}] existing={result['existing']} fetched={result['fetched']} "
            f"appended={result['appended']} total={result['total']} "
            f"validation_ok={result['validation_ok']} head={state.get('head_ts')}"
        )
        if not result["validation_ok"]:
            print(f"[{instrument}] VALIDATION_FAILED (nothing written): "
                  f"{json.dumps(result['validation'], sort_keys=True)}")
            exit_code = 3
    if exit_code == 0:
        init_state_if_missing()
    return exit_code


def init_state_if_missing() -> None:
    """Ensure state dir/files exist so operators can inspect the archive."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
