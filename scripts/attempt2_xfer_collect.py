"""Attempt #2 transfer run: download the FROZEN Coinbase BTC-USD 1h window.

Protocol: docs/ATTEMPT2_PROTOCOL.md Appendix A (frozen before any
historical data was fetched). Window [2025-06-01, 2026-06-01) UTC,
8,760 hourly bars, fully preceding attempt #1's dataset start.

This script performs INTEGRITY VALIDATION ONLY — it archives raw
pages write-once, normalizes to CSV + Parquet + manifest with
SHA-256, and validates bar integrity. It computes NO strategy
targets and NO PnL of any kind.
"""

from __future__ import annotations

import argparse
import json
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quant_lab.data.coinbase_public import (
    GRANULARITY_1H,
    fetch_candles_page,
    parse_coinbase_candles,
)
from quant_lab.data.store import archive_raw, bars_to_csv, build_manifest, write_parquet
from quant_lab.data.validation import validate_bars

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data" / "attempt2-xfer"
RAW_PAGES = BASE / "raw" / "pages"
PRODUCT = "BTC-USD"

WINDOW_START = datetime(2025, 6, 1, tzinfo=UTC)
WINDOW_END = datetime(2026, 6, 1, tzinfo=UTC)  # exclusive
EXPECTED_BARS = 8760
PAGE_DAYS = 12  # 288 hourly candles per page (below Coinbase's 300 cap)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product", default=PRODUCT)
    parser.add_argument("--start", default=WINDOW_START.isoformat())
    parser.add_argument("--end", default=WINDOW_END.isoformat())
    parser.add_argument("--page-days", type=int, default=PAGE_DAYS)
    return parser.parse_args(argv)


def page_windows(start: datetime, end: datetime, page_days: int) -> list[tuple[datetime, datetime]]:
    """Half-open [a, b) page windows covering [start, end)."""
    if page_days < 1:
        raise ValueError("page_days must be >= 1")
    windows: list[tuple[datetime, datetime]] = []
    cursor = start
    step = timedelta(days=page_days)
    while cursor < end:
        nxt = min(cursor + step, end)
        windows.append((cursor, nxt))
        cursor = nxt
    return windows


def collect(product: str, start: datetime, end: datetime, page_days: int) -> dict:
    bars = []
    for a, b in page_windows(start, end, page_days):
        payload = fetch_candles_page(product, GRANULARITY_1H, start=a, end=b)
        archive_raw(
            RAW_PAGES
            / f"coinbase_{product}_3600_{int(a.timestamp())}_{int(b.timestamp())}.json",
            payload,
        )
        bars.extend(parse_coinbase_candles(payload, product))
    bars.sort(key=lambda x: x.ts)
    # De-duplicate by ts (page boundaries are half-open; a venue
    # boundary reprint would still be caught by validation dup check).
    seen: set = set()
    deduped = []
    for bar in bars:
        if bar.ts not in seen:
            seen.add(bar.ts)
            deduped.append(bar)
    return {"bars": deduped, "fetched": len(bars)}


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    start = datetime.fromisoformat(args.start)
    end = datetime.fromisoformat(args.end)
    if start.tzinfo is None or end.tzinfo is None:
        print("WINDOW_ERROR: --start/--end must be timezone-aware")
        return 2
    stem = (
        f"{args.product.replace('-', '')}_1h_"
        f"{start.strftime('%Y%m%dT%H%M')}_to_{end.strftime('%Y%m%dT%H%M')}"
    )
    try:
        result = collect(args.product, start, end, args.page_days)
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError) as exc:
        print(f"FETCH_FAIL: {exc}")
        return 2
    bars = result["bars"]
    if not bars:
        print("FETCH_FAIL: no bars returned for window")
        return 2
    report = validate_bars(bars, timedelta(hours=1))
    ok = report.ok
    csv_bytes = bars_to_csv(bars)
    BASE.mkdir(parents=True, exist_ok=True)
    (BASE / f"{stem}.csv").write_bytes(csv_bytes)
    parquet_hash = write_parquet(bars, BASE / f"{stem}.parquet")
    manifest = build_manifest(
        bars,
        csv_bytes,
        source=(
            "coinbase public api.exchange.coinbase.com/products candles "
            f"{args.product} granularity=3600 (attempt2-xfer frozen window)"
        ),
    )
    (BASE / f"{stem}.manifest.json").write_text(manifest.to_json())
    print(f"stem={stem}")
    print(f"bars={len(bars)} fetched={result['fetched']}")
    print(f"parquet_sha256={parquet_hash}")
    print(json.dumps(report.to_dict(), indent=2))
    print(manifest.to_json())
    print(f"VALIDATION_OK={ok}")
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())
