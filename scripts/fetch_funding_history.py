"""Fetch BTCUSDT perp funding-rate history (public fapi, no credentials).

Each raw page is archived write-once under data/raw/funding_pages/;
the merged series is written to data/processed/ as JSON records sorted
by funding_time. Exits 2 if the endpoint fails mid-pagination.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quant_lab.data.funding import (
    fetch_funding_page,
    fetch_funding_range,
    funding_to_records,
)

ROOT = Path(__file__).resolve().parents[1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=float, default=180.0)
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--page-limit", type=int, default=1000)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    end = datetime.now(UTC)
    start = end - timedelta(days=args.days)
    raw_pages = ROOT / "data" / "raw" / "funding_pages"

    def archiving_fetcher(symbol, limit, start_time_ms, end_time_ms):
        payload = fetch_funding_page(
            symbol, limit=limit, start_time_ms=start_time_ms, end_time_ms=end_time_ms
        )
        raw_pages.mkdir(parents=True, exist_ok=True)
        path = raw_pages / f"funding_{symbol}_{start_time_ms}.json"
        digest = hashlib.sha256(payload).hexdigest()
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise FileExistsError(f"immutable raw archive conflict at {path}")
        if not path.exists():
            path.write_bytes(payload)
        return payload

    try:
        rows = fetch_funding_range(
            args.symbol,
            start,
            end,
            page_limit=args.page_limit,
            page_fetcher=archiving_fetcher,
        )
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
        print(f"FETCH_FAIL: {exc}")
        return 2
    if not rows:
        print("FETCH_FAIL: no funding records returned for range")
        return 2
    stem = (
        f"{args.symbol}_funding_"
        f"{start.strftime('%Y%m%dT%H%M')}_to_{end.strftime('%Y%m%dT%H%M')}"
    )
    processed = ROOT / "data" / "processed"
    processed.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(funding_to_records(rows), indent=2).encode()
    (processed / f"{stem}.json").write_bytes(blob)
    print(f"stem={stem}")
    print(f"records={len(rows)}")
    print(f"range={rows[0][0].isoformat()} .. {rows[-1][0].isoformat()}")
    print(f"content_sha256={hashlib.sha256(blob).hexdigest()}")
    print(f"min_rate={min(r for _, r in rows)} max_rate={max(r for _, r in rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
