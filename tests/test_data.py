"""Phase 1: validation, immutable store, manifests, Binance parsing."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant_lab.data.binance_public import parse_klines
from quant_lab.data.models import Bar
from quant_lab.data.store import (
    archive_raw,
    bars_to_csv,
    build_manifest,
    csv_to_bars,
    write_parquet,
)
from quant_lab.data.synthetic import synthetic_bars
from quant_lab.data.validation import validate_bars

MIN1 = timedelta(minutes=1)


def bar(ts, close="100", open_="100", high="101", low="99", volume="10"):
    return Bar(
        ts=ts,
        open=Decimal(open_),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal(volume),
    )


def test_clean_synthetic_bars_pass():
    bars = synthetic_bars(50, seed=1)
    report = validate_bars(bars, MIN1)
    assert report.ok, report.to_dict()
    assert report.row_count == 50


def test_duplicate_and_non_monotonic_detected():
    t0 = datetime(2024, 1, 1, tzinfo=UTC)
    bars = [bar(t0), bar(t0), bar(t0 - MIN1)]
    report = validate_bars(bars, MIN1)
    assert report.duplicate_timestamps == 1
    assert report.non_monotonic_steps >= 1
    assert not report.ok


def test_missing_intervals_detected():
    t0 = datetime(2024, 1, 1, tzinfo=UTC)
    bars = [bar(t0), bar(t0 + 3 * MIN1)]
    report = validate_bars(bars, MIN1)
    assert report.missing_intervals == 2
    assert len(report.missing_timestamps) == 2


def test_invalid_ohlc_and_negative_flags():
    t0 = datetime(2024, 1, 1, tzinfo=UTC)
    bars = [bar(t0, close="102", high="101")]  # high < close
    report = validate_bars(bars, MIN1)
    assert report.invalid_ohlc == 1


def test_outlier_jump_detected():
    t0 = datetime(2024, 1, 1, tzinfo=UTC)
    bars = [bar(t0, close="100"), bar(t0 + MIN1, close="130", open_="130", high="131", low="129")]
    report = validate_bars(bars, MIN1)
    assert report.outlier_jumps == 1


def test_csv_roundtrip_and_manifest_reproducible():
    bars = synthetic_bars(20, seed=7)
    blob = bars_to_csv(bars)
    restored = csv_to_bars(blob)
    assert restored == bars
    m1 = build_manifest(bars, blob, source="synthetic-test")
    m2 = build_manifest(
        list(reversed(bars)), bars_to_csv(list(reversed(bars))), source="synthetic-test"
    )
    assert m1.content_sha256 == m2.content_sha256
    assert m1.row_count == 20
    assert m1.schema_version == "bars.v1"
    assert m1.instrument == bars[0].instrument


def test_raw_archive_is_immutable(tmp_path):
    path = tmp_path / "raw" / "payload.json"
    digest = archive_raw(path, b"{}")
    assert archive_raw(path, b"{}") == digest  # same payload idempotent
    with pytest.raises(FileExistsError):
        archive_raw(path, b'{"different": true}')


def test_parquet_roundtrip(tmp_path):
    pa = pytest.importorskip("pyarrow")
    bars = synthetic_bars(10, seed=3)
    out = tmp_path / "bars.parquet"
    digest = write_parquet(bars, out)
    assert digest
    import pyarrow.parquet as pq

    table = pq.read_table(out)
    assert table.num_rows == 10
    assert pa.table(table.column_names and table).num_rows == 10


def test_binance_klines_fixture_parse():
    payload = json.dumps(
        [
            [1704067200000, "42000.00", "42100.00", "41900.00", "42050.00", "12.5", 1704067259999],
            [1704067260000, "42050.00", "42200.00", "42000.00", "42150.00", "9.25", 1704067319999],
        ]
    )
    bars = parse_klines(payload)
    assert len(bars) == 2
    assert bars[0].ts == datetime(2024, 1, 1, tzinfo=UTC)
    assert bars[0].close == Decimal("42050.00")
    assert bars[1].volume == Decimal("9.25")
    assert bars[0].venue == "binance"
