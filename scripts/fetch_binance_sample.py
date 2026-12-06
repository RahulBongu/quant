"""Fetch one public Binance dataset (BTCUSDT 1m) into the Phase 1 pipeline.

Read-only public GET, no credentials. Raw payload archived write-once,
then parsed, validated, normalized to CSV + Parquet with a manifest.
Exits 2 (NOT VERIFIED) if the public endpoint is unreachable.
"""

from __future__ import annotations

import json
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

from quant_lab.data.binance_public import fetch_klines, parse_klines
from quant_lab.data.store import archive_raw, bars_to_csv, build_manifest, write_parquet
from quant_lab.data.validation import validate_bars

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    try:
        payload = fetch_klines("BTCUSDT", "1m", limit=500)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"FETCH_FAIL: {exc}")
        return 2
    today = datetime.now(UTC).strftime("%Y%m%d")
    raw_path = ROOT / "data" / "raw" / f"binance_BTCUSDT_1m_{today}.json"
    digest = archive_raw(raw_path, payload)
    bars = parse_klines(payload, "BTCUSDT")
    report = validate_bars(bars, timedelta(minutes=1))
    csv_bytes = bars_to_csv(bars)
    processed = ROOT / "data" / "processed"
    processed.mkdir(parents=True, exist_ok=True)
    (processed / f"BTCUSDT_1m_{today}.csv").write_bytes(csv_bytes)
    parquet_hash = write_parquet(bars, processed / f"BTCUSDT_1m_{today}.parquet")
    manifest = build_manifest(bars, csv_bytes, source="binance public api/v3/klines BTCUSDT 1m")
    (processed / f"BTCUSDT_1m_{today}.manifest.json").write_text(manifest.to_json())
    print(f"raw_sha256={digest}")
    print(f"parquet_sha256={parquet_hash}")
    print(json.dumps(report.to_dict(), indent=2))
    print(manifest.to_json())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
