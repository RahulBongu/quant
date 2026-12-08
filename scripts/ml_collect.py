"""ML-H01: download the FROZEN Coinbase BTC-USD 1m window, integrity only.

Protocol: docs/ATTEMPT2_PROTOCOL.md Appendix B (frozen BEFORE any
historical outcomes were fetched for this run). Window
[2024-01-01T00:00Z, 2026-01-01T00:00Z) = 731 days = 1,052,640 one-minute bars.
Coinbase caps a candles request at 300 candles, so paging uses
5-hour (300-bar) windows; raw pages are write-once archived.

This script performs INTEGRITY VALIDATION ONLY — it archives raw
pages, normalizes to CSV + Parquet + manifest with SHA-256, and
validates bar integrity at 1m. It computes NO features, NO labels,
and NO strategy/PnL outcomes.
"""

from __future__ import annotations

import argparse
import json
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quant_lab.data.coinbase_public import (
    GRANULARITY_1M,
    fetch_candles_page,
    parse_coinbase_candles,
)
from quant_lab.data.store import archive_raw, bars_to_csv, build_manifest, write_parquet
from quant_lab.data.validation import validate_bars

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data" / "ml-h01"
RAW_PAGES = BASE / "raw" / "pages"
PRODUCT = "BTC-USD"

WINDOW_START = datetime(2024, 1, 1, tzinfo=UTC)
WINDOW_END = datetime(2026, 1, 1, tzinfo=UTC)  # exclusive
EXPECTED_1M_BARS = 1_052_640  # 731 days x 1440 (2024 leap + 2025)
PAGE_HOURS = 5  # 300 one-minute candles (Coinbase page cap)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product", default=PRODUCT)
    parser.add_argument("--start", default=WINDOW_START.isoformat())
    parser.add_argument("--end", default=WINDOW_END.isoformat())
    parser.add_argument("--page-hours", type=int, default=PAGE_HOURS)
    return parser.parse_args(argv)


def page_windows(
    start: datetime, end: datetime, page_hours: int
) -> list[tuple[datetime, datetime]]:
    """Half-open [a, b) page windows covering [start, end)."""
    if page_hours < 1:
        raise ValueError("page_hours must be >= 1")
    windows: list[tuple[datetime, datetime]] = []
    cursor = start
    step = timedelta(hours=page_hours)
    while cursor < end:
        nxt = min(cursor + step, end)
        windows.append((cursor, nxt))
        cursor = nxt
    return windows


def collect(product: str, start: datetime, end: datetime, page_hours: int) -> dict:
    bars = []
    windows = page_windows(start, end, page_hours)
    for idx, (a, b) in enumerate(windows):
        payload = fetch_candles_page(product, GRANULARITY_1M, start=a, end=b)
        archive_raw(
            RAW_PAGES
            / f"coinbase_{product}_60_{int(a.timestamp())}_{int(b.timestamp())}.json",
            payload,
        )
        bars.extend(parse_coinbase_candles(payload, product))
        if (idx + 1) % 500 == 0:
            print(f"progress: {idx + 1}/{len(windows)} pages")
    bars.sort(key=lambda x: x.ts)
    seen: set = set()
    deduped = []
    for bar in bars:
        if bar.ts not in seen:
            seen.add(bar.ts)
            deduped.append(bar)
    in_window = [b for b in deduped if start <= b.ts < end]
    return {"bars": in_window, "fetched": len(bars), "pages": len(windows)}


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    start = datetime.fromisoformat(args.start)
    end = datetime.fromisoformat(args.end)
    if start.tzinfo is None or end.tzinfo is None:
        print("WINDOW_ERROR: --start/--end must be timezone-aware")
        return 2
    stem = (
        f"{args.product.replace('-', '')}_1m_"
        f"{start.strftime('%Y%m%dT%H%M')}_to_{end.strftime('%Y%m%dT%H%M')}"
    )
    try:
        result = collect(args.product, start, end, args.page_hours)
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError) as exc:
        print(f"FETCH_FAIL: {exc}")
        return 2
    bars = result["bars"]
    if not bars:
        print("FETCH_FAIL: no bars returned for window")
        return 2
    report = validate_bars(bars, timedelta(minutes=1))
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
            f"{args.product} granularity=60 (ML-H01 frozen window)"
        ),
    )
    (BASE / f"{stem}.manifest.json").write_text(manifest.to_json())
    print(f"stem={stem}")
    print(f"bars={len(bars)} fetched={result['fetched']} pages={result['pages']}")
    print(f"expected={EXPECTED_1M_BARS} exact={len(bars) == EXPECTED_1M_BARS}")
    print(f"parquet_sha256={parquet_hash}")
    print(json.dumps(report.to_dict(), indent=2))
    print(manifest.to_json())
    print(f"VALIDATION_OK={ok}")
    return 0 if (ok and len(bars) == EXPECTED_1M_BARS) else 3


if __name__ == "__main__":
    raise SystemExit(main())
