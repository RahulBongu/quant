"""Fetch a multi-day public Binance history (BTCUSDT 1m) via pagination.

Read-only public GETs, no credentials. Each raw page is archived
write-once under data/raw/pages/; normalized CSV + Parquet + manifest go
to data/processed/ like the Phase 1 sample. The trailing in-progress
candle is excluded ([start, end) with end floored to the minute).
Exits 2 if the endpoint fails mid-pagination (nothing normalized;
already-archived pages remain for inspection/resume).
"""

from __future__ import annotations

import argparse
import json
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quant_lab.data.binance_public import fetch_bars_range, fetch_klines_page
from quant_lab.data.store import archive_raw, bars_to_csv, build_manifest, write_parquet
from quant_lab.data.validation import validate_bars

ROOT = Path(__file__).resolve().parents[1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=float, default=30.0)
    parser.add_argument("--instrument", default="BTCUSDT")
    parser.add_argument("--interval", default="1m")
    parser.add_argument("--page-limit", type=int, default=1000)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    end = datetime.now(UTC).replace(second=0, microsecond=0)
    start = end - timedelta(days=args.days)
    raw_pages = ROOT / "data" / "raw" / "pages"

    def archiving_fetcher(instrument, interval, limit, start_time_ms, end_time_ms):
        payload = fetch_klines_page(
            instrument,
            interval,
            limit=limit,
            start_time_ms=start_time_ms,
            end_time_ms=end_time_ms,
        )
        archive_raw(raw_pages / f"binance_{instrument}_{interval}_{start_time_ms}.json", payload)
        return payload

    try:
        bars = fetch_bars_range(
            args.instrument,
            args.interval,
            start,
            end,
            page_limit=args.page_limit,
            page_fetcher=archiving_fetcher,
        )
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
        print(f"FETCH_FAIL: {exc}")
        return 2
    if not bars:
        print("FETCH_FAIL: no bars returned for range")
        return 2
    interval_td = timedelta(minutes=1) if args.interval == "1m" else timedelta(hours=1)
    report = validate_bars(bars, interval_td)
    stem = (
        f"{args.instrument}_{args.interval}_"
        f"{start.strftime('%Y%m%dT%H%M')}_to_{end.strftime('%Y%m%dT%H%M')}"
    )
    csv_bytes = bars_to_csv(bars)
    processed = ROOT / "data" / "processed"
    processed.mkdir(parents=True, exist_ok=True)
    (processed / f"{stem}.csv").write_bytes(csv_bytes)
    parquet_hash = write_parquet(bars, processed / f"{stem}.parquet")
    manifest = build_manifest(
        bars,
        csv_bytes,
        source=f"binance public api/v3/klines {args.instrument} {args.interval} paginated",
    )
    (processed / f"{stem}.manifest.json").write_text(manifest.to_json())
    print(f"stem={stem}")
    print(f"bars={len(bars)}")
    print(f"parquet_sha256={parquet_hash}")
    print(json.dumps(report.to_dict(), indent=2))
    print(manifest.to_json())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
