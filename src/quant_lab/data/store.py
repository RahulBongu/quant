"""Immutable raw archive, normalization, manifests (Phase 1).

Raw bytes are archived write-once. Normalized datasets are deterministic:
sorted by timestamp, fixed CSV formatting, SHA-256 content hash in a
manifest (venue, instrument, schema version, range, source, hash).
Re-running normalization on the same raw input yields the same hash.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from quant_lab.data.models import Bar

SCHEMA_VERSION = "bars.v1"
CSV_FIELDS = ["ts", "instrument", "venue", "open", "high", "low", "close", "volume"]


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def archive_raw(path: Path, payload: bytes) -> str:
    """Write raw payload once. Raises if a different payload exists there."""
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = sha256_hex(payload)
    if path.exists():
        existing = path.read_bytes()
        if sha256_hex(existing) != digest:
            raise FileExistsError(f"immutable raw archive conflict at {path}")
        return digest
    path.write_bytes(payload)
    return digest


def bars_to_csv(bars: list[Bar]) -> bytes:
    """Deterministic CSV: sorted by ts, fixed precision formatting.

    Duplicate timestamps are rejected so normalization cannot silently
    keep conflicting rows or hide a malformed input.
    """
    ordered = sorted(bars, key=lambda b: b.ts)
    if len({b.ts for b in ordered}) != len(ordered):
        raise ValueError("duplicate bar timestamps cannot be normalized")
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_FIELDS)
    for b in ordered:
        writer.writerow(
            [
                b.ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                b.instrument,
                b.venue,
                format(b.open.normalize(), "f"),
                format(b.high.normalize(), "f"),
                format(b.low.normalize(), "f"),
                format(b.close.normalize(), "f"),
                format(b.volume.normalize(), "f"),
            ]
        )
    return buf.getvalue().encode()


def csv_to_bars(data: bytes) -> list[Bar]:
    """Parse the canonical bars.v1 CSV, rejecting schema/order drift."""
    reader = csv.DictReader(io.StringIO(data.decode()))
    if reader.fieldnames != CSV_FIELDS:
        raise ValueError(f"unexpected CSV schema: {reader.fieldnames!r}")
    bars: list[Bar] = []
    seen: set[datetime] = set()
    previous: datetime | None = None
    for line_no, row in enumerate(reader, start=2):
        if None in row or any(row[field] is None for field in CSV_FIELDS):
            raise ValueError(f"malformed bars CSV at line {line_no}")
        try:
            ts = datetime.strptime(row["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            bar = Bar(
                ts=ts,
                open=Decimal(row["open"]),
                high=Decimal(row["high"]),
                low=Decimal(row["low"]),
                close=Decimal(row["close"]),
                volume=Decimal(row["volume"]),
                instrument=row["instrument"],
                venue=row["venue"],
            )
        except (TypeError, ValueError, ArithmeticError) as exc:
            raise ValueError(f"malformed bars CSV at line {line_no}: {exc}") from exc
        if ts in seen:
            raise ValueError(f"duplicate bar timestamp at line {line_no}: {ts.isoformat()}")
        if previous is not None and ts <= previous:
            raise ValueError(f"bars CSV is not strictly chronological at line {line_no}")
        seen.add(ts)
        previous = ts
        bars.append(bar)
    return bars


@dataclass(frozen=True)
class DatasetManifest:
    venue: str
    instrument: str
    schema_version: str
    row_count: int
    start_ts: str | None
    end_ts: str | None
    content_sha256: str
    source: str
    downloaded_at: str

    def to_dict(self) -> dict:
        return {
            "venue": self.venue,
            "instrument": self.instrument,
            "schema_version": self.schema_version,
            "row_count": self.row_count,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "content_sha256": self.content_sha256,
            "source": self.source,
            "downloaded_at": self.downloaded_at,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True)


def build_manifest(
    bars: list[Bar], content: bytes, source: str, downloaded_at: datetime | None = None
) -> DatasetManifest:
    ordered = sorted(bars, key=lambda b: b.ts)
    if len({b.ts for b in ordered}) != len(ordered):
        raise ValueError("duplicate bar timestamps cannot be manifested")
    if ordered and len({(b.instrument, b.venue) for b in ordered}) != 1:
        raise ValueError("manifest requires one instrument/venue pair")
    when = (downloaded_at or datetime.now(UTC)).astimezone(UTC)
    return DatasetManifest(
        venue=ordered[0].venue if ordered else "unknown",
        instrument=ordered[0].instrument if ordered else "unknown",
        schema_version=SCHEMA_VERSION,
        row_count=len(ordered),
        start_ts=ordered[0].ts.isoformat() if ordered else None,
        end_ts=ordered[-1].ts.isoformat() if ordered else None,
        content_sha256=sha256_hex(content),
        source=source,
        downloaded_at=when.isoformat(),
    )


def write_parquet(bars: list[Bar], path: Path) -> str:
    """Write normalized bars as Parquet via pyarrow (optional dependency).

    Returns SHA-256 of the file bytes. Raises ImportError if pyarrow absent.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    ordered = sorted(bars, key=lambda b: b.ts)
    table = pa.table(
        {
            "ts": pa.array([b.ts for b in ordered], type=pa.timestamp("us", tz="UTC")),
            "instrument": pa.array([b.instrument for b in ordered]),
            "venue": pa.array([b.venue for b in ordered]),
            "open": pa.array([float(b.open) for b in ordered]),
            "high": pa.array([float(b.high) for b in ordered]),
            "low": pa.array([float(b.low) for b in ordered]),
            "close": pa.array([float(b.close) for b in ordered]),
            "volume": pa.array([float(b.volume) for b in ordered]),
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path)
    return sha256_hex(path.read_bytes())
