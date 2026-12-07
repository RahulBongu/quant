"""Bar timeframe aggregation (1m -> 5m/15m/1h) for lower-turnover research.

Buckets are UTC-aligned to the epoch. Only COMPLETE buckets (every source
bar present, contiguous) are emitted; partial/gapped buckets are dropped
rather than fabricated. Aggregation is causal: a bucket's close is known
only at bucket end, matching the simulator's bar-timing contract.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from quant_lab.data.models import Bar

FUNDING_BARS_1M = 480  # 8h funding cadence expressed in 1-minute bars


def funding_interval_bars(target_minutes: int) -> int:
    """Funding cadence in target-timeframe bars (8h / timeframe)."""
    if target_minutes <= 0 or FUNDING_BARS_1M % target_minutes:
        raise ValueError(f"target_minutes must divide {FUNDING_BARS_1M}: {target_minutes}")
    return FUNDING_BARS_1M // target_minutes


def bars_per_day(target_minutes: int) -> int:
    if target_minutes <= 0 or 1440 % target_minutes:
        raise ValueError(f"target_minutes must divide 1440: {target_minutes}")
    return 1440 // target_minutes


def aggregate_bars(
    bars: list[Bar], source_minutes: int = 1, target_minutes: int = 5
) -> list[Bar]:
    """Aggregate uniform-interval bars into complete wider buckets."""
    if source_minutes <= 0 or target_minutes <= 0 or target_minutes % source_minutes:
        raise ValueError(
            f"target_minutes ({target_minutes}) must be a positive multiple of "
            f"source_minutes ({source_minutes})"
        )
    if target_minutes == source_minutes:
        return list(bars)
    per_bucket = target_minutes // source_minutes
    bucket_seconds = target_minutes * 60
    step = timedelta(minutes=source_minutes)
    buckets: dict[int, list[Bar]] = {}
    instruments = set()
    for bar in bars:
        instruments.add(bar.instrument)
        key = int(bar.ts.timestamp()) // bucket_seconds
        buckets.setdefault(key, []).append(bar)
    if len(instruments) > 1:
        raise ValueError(f"mixed instruments in aggregation input: {sorted(instruments)}")
    out: list[Bar] = []
    for key in sorted(buckets):
        members = sorted(buckets[key], key=lambda b: b.ts)
        if len(members) != per_bucket:
            continue  # incomplete bucket dropped
        if any(members[i + 1].ts - members[i].ts != step for i in range(len(members) - 1)):
            continue  # gapped bucket dropped
        first = members[0]
        out.append(
            Bar(
                ts=datetime.fromtimestamp(key * bucket_seconds, tz=UTC),
                open=first.open,
                high=max(b.high for b in members),
                low=min(b.low for b in members),
                close=members[-1].close,
                volume=sum(b.volume for b in members),
                instrument=first.instrument,
                venue=first.venue,
            )
        )
    return out
