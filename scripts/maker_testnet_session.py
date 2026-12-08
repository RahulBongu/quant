"""Binance Spot Testnet maker session (fake funds; NO mainnet path).

Modes:

- ``--check``: validate credentials, connectivity, symbol filters and the
  testnet book; places nothing. Run this first after creating keys.
- default (no ``--execute``): dry-run preview using the paper maker
  simulator (no credentials, no orders).
- ``--execute``: real LIMIT orders on Binance Spot Testnet only. The client
  refuses any non-testnet host; live/mainnet trading remains disabled.

What this measures: actual resting-order fill mechanics (venue truth) at
the same MRv3 decisions used by the maker candidate. Testnet liquidity and
prices differ from mainnet, so fills here are instrumentation evidence, not
strategy/PnL evidence and never a promotion basis.

Safety: risk gateway applied to every order; one resting order max; expiry
after --max-rest-bars; fail-closed on feed/venue uncertainty; cancel on exit
(including SIGTERM); stale ``ql-`` orders block startup unless
``--cancel-stale`` is given.

Exit codes: 0 completed, 1 config/usage, 2 unreachable/check failed,
3 fault-stop, 130 owner abort.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
import urllib.error
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from quant_lab.backtest.maker import MAKER_BASE, MakerEngine
from quant_lab.data.aggregation import aggregate_bars
from quant_lab.data.live_feed import FeedIntegrityError, PollingBarSource, PollingFeedConfig
from quant_lab.execution.binance_testnet import (
    TESTNET_BASE_URL,
    BinanceTestnetClient,
    SymbolRules,
    TestnetAPIError,
    TestnetCredentialsError,
    TestnetError,
    load_env_file,
    parse_symbol_rules,
)
from quant_lab.execution.testnet_maker import (
    CLIENT_ID_PREFIX,
    TestnetOrderRunner,
    stale_session_orders,
)
from quant_lab.monitoring.metrics import percentiles
from quant_lab.risk.gateway import (
    KillSwitch,
    OrderIntent,
    PortfolioState,
    RiskConfig,
    RiskGateway,
)
from quant_lab.strategies.baselines import mean_reversion_v3_targets, v3_specs

ROOT = Path(__file__).resolve().parents[1]
QUOTE_EQUITY = Decimal("10000")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=float, default=2.0)
    parser.add_argument("--poll-seconds", type=float, default=60.0)
    parser.add_argument("--instrument", default="BTCUSDT")
    parser.add_argument("--decision-minutes", type=int, default=60, choices=[5, 15, 60])
    parser.add_argument(
        "--entry-z", type=float, default=None, help="override MR entry_z (probe when set)"
    )
    parser.add_argument("--warmup-hours", type=int, default=168)
    parser.add_argument("--max-idle-polls", type=int, default=5)
    parser.add_argument("--max-rest-bars", type=int, default=60)
    parser.add_argument("--offset-bps", type=float, default=0.0)
    parser.add_argument(
        "--notional", type=float, default=25.0, help="target order notional (quote)"
    )
    parser.add_argument("--max-order-notional", type=float, default=100.0)
    parser.add_argument("--execute", action="store_true", help="place REAL testnet orders")
    parser.add_argument("--check", action="store_true", help="validate setup only; place nothing")
    parser.add_argument(
        "--cancel-stale",
        action="store_true",
        help="cancel pre-existing ql-* testnet orders before starting",
    )
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument(
        "--env-file",
        type=Path,
        default=ROOT / ".env",
        help="local file with the two testnet key names (values never logged)",
    )
    args = parser.parse_args(argv)
    if args.check and args.execute:
        parser.error("--check and --execute are mutually exclusive")
    if args.notional <= 0 or args.max_order_notional <= 0:
        parser.error("--notional and --max-order-notional must be positive")
    return args


def _log(message: str) -> None:
    print(f"[{datetime.now(UTC).strftime('%H:%M:%S')}Z] {message}", flush=True)


def _is_auth_error(exc: TestnetError) -> bool:
    return isinstance(exc, TestnetAPIError) and exc.code in (-2014, -2015, -1022)


def _retry(fn, *, attempts: int = 3, delay: float = 2.0, label: str = "venue call"):
    for attempt in range(attempts):
        try:
            return fn()
        except TestnetError as exc:
            if _is_auth_error(exc) or attempt == attempts - 1:
                raise
            _log(f"{label} failed (attempt {attempt + 1}): {exc}; retrying")
            time.sleep(delay * (attempt + 1))
    raise AssertionError("unreachable")  # pragma: no cover


def build_client(args: argparse.Namespace) -> BinanceTestnetClient:
    client = BinanceTestnetClient.from_env()
    offset = client.sync_time()
    _log(f"testnet connected: {TESTNET_BASE_URL} (server offset {offset} ms)")
    return client


def run_check(args: argparse.Namespace) -> int:
    try:
        client = build_client(args)
        account = client.account()
        rules = parse_symbol_rules(client.exchange_info(args.instrument), args.instrument)
        book = client.book_ticker(args.instrument)
    except TestnetCredentialsError as exc:
        print(f"CHECK_FAILED: {exc}")
        return 2
    except (TestnetError, urllib.error.URLError, OSError) as exc:
        print(f"CHECK_FAILED: {exc}")
        return 2
    if not account.get("canTrade", False):
        print("CHECK_FAILED: testnet account canTrade=false")
        return 2
    balances = {
        row["asset"]: row["free"]
        for row in account.get("balances", [])
        if Decimal(str(row.get("free", "0"))) > 0
    }
    shown = {
        asset: balances[asset]
        for asset in (rules.base_asset, rules.quote_asset)
        if asset in balances
    }
    print("TESTNET CHECK OK")
    print(f"base_url: {TESTNET_BASE_URL}")
    print(f"symbol: {args.instrument} ({rules.base_asset}/{rules.quote_asset})")
    print(
        "filters: "
        f"qty[{rules.min_qty}, {rules.max_qty}] step {rules.step_size}; "
        f"price[{rules.min_price}, {rules.max_price}] tick {rules.tick_size}; "
        f"min_notional {rules.min_notional}"
    )
    print(f"book: bid {book.get('bidPrice')} / ask {book.get('askPrice')}")
    print("balances: " + (", ".join(f"{k}={v}" for k, v in shown.items()) or "none"))
    print("testnet only: fake funds; mainnet impossible by construction")
    return 0


def _build_risk(args: argparse.Namespace) -> RiskGateway:
    config = RiskConfig(
        max_order_notional=Decimal(str(args.max_order_notional)),
        max_gross_notional=Decimal(str(args.max_order_notional * 2)),
        max_per_instrument_notional=Decimal(str(args.max_order_notional * 2)),
        max_leverage=Decimal("1"),
        daily_loss_limit=Decimal("250"),
        max_drawdown=Decimal("250"),
        allowed_instruments=frozenset({args.instrument}),
        max_staleness_seconds=180.0,
        account_equity=QUOTE_EQUITY,
    )
    return RiskGateway(config, KillSwitch())


def _order_price(
    side: str,
    *,
    bid: Decimal | None,
    ask: Decimal | None,
    fallback_close: Decimal,
    offset_bps: Decimal,
) -> Decimal:
    """Passive reference: join testnet best bid/ask; fall back to bar close."""
    offset = offset_bps / Decimal("10000")
    if side == "BUY":
        reference = bid if bid is not None and bid > 0 else fallback_close
        return reference * (1 - offset)
    reference = ask if ask is not None and ask > 0 else fallback_close
    return reference * (1 + offset)


def _client_order_id(bucket_ts: datetime, seq: int) -> str:
    return f"{CLIENT_ID_PREFIX}{int(bucket_ts.timestamp() * 1000)}-{seq:03d}"


def _write_event(fh, event: dict, phase: str) -> None:
    fh.write(json.dumps({**event, "phase": phase}) + "\n")


def _manage_execution(
    *,
    runner: TestnetOrderRunner,
    rules: SymbolRules,
    gateway: RiskGateway,
    state: PortfolioState,
    target: int,
    base_quantity: Decimal,
    bar_ts: datetime,
    bar_index: int,
    bucket_ts: datetime,
    seq: int,
    args: argparse.Namespace,
    bid: Decimal | None,
    ask: Decimal | None,
    fallback_close: Decimal,
    available_base: Decimal | None = None,
) -> tuple[list[dict], int]:
    """Mirror the simulator's one-resting-order state machine against venue truth."""
    events: list[dict] = []
    desired = Decimal(target) * base_quantity
    gap = desired - (runner.position + runner.working_quantity)
    if runner.resting is not None:
        if gap == 0:
            return events, seq
        resting_side = runner.resting.side
        if (resting_side == "BUY") == (gap > 0):
            return events, seq  # still pointing the right way; let it work
        events.extend(
            runner.cancel(bar_ts, reason="target_changed", bar_index=bar_index)
        )
        if runner.guard_tripped:
            return events, seq
        gap = desired - runner.position
    if gap == 0:
        return events, seq
    side = "BUY" if gap > 0 else "SELL"
    raw_price = _order_price(
        side,
        bid=bid,
        ask=ask,
        fallback_close=fallback_close,
        offset_bps=Decimal(str(args.offset_bps)),
    )
    try:
        limit_price = rules.quantize_price(raw_price, side)
        quantity = rules.quantize_quantity(abs(gap))
        rules.validate_notional(quantity, limit_price)
    except ValueError as exc:
        events.append(
            {
                "type": "order_rejected_locally",
                "ts": bar_ts.isoformat(),
                "reason": str(exc),
                "side": side,
                "raw_price": str(raw_price),
                "quantity": str(abs(gap)),
            }
        )
        return events, seq
    if side == "SELL" and available_base is not None and quantity > available_base:
        events.append(
            {
                "type": "order_rejected_locally",
                "ts": bar_ts.isoformat(),
                "reason": "insufficient testnet base balance for SELL",
                "side": side,
                "quantity": str(quantity),
                "available_base": str(available_base),
            }
        )
        return events, seq
    seq += 1
    client_order_id = _client_order_id(bucket_ts, seq)
    intent = OrderIntent(
        strategy_id="mr-maker-testnet",
        instrument=args.instrument,
        side=side,
        quantity=quantity,
        reference_price=limit_price,
        order_type="LIMIT",
        client_order_id=client_order_id,
        ts=bar_ts,
        is_reducing=abs(runner.position + (quantity if side == "BUY" else -quantity))
        < abs(runner.position),
    )
    state.last_bar_ts = bar_ts
    decision = gateway.evaluate(intent, state, now=bar_ts)
    if decision.rejected:
        events.append(
            {
                "type": "risk_rejected",
                "ts": bar_ts.isoformat(),
                "client_order_id": client_order_id,
                "reasons": list(decision.reasons),
            }
        )
        return events, seq
    events.extend(
        runner.place(
            side=side,
            limit_price=limit_price,
            quantity=quantity,
            ts=bar_ts,
            bar_index=bar_index,
            client_order_id=client_order_id,
        )
    )
    for event in reversed(events):
        if event.get("type") == "order_placed":
            event["decision_target"] = target
            event["mainnet_close"] = str(fallback_close)
            event["testnet_bid"] = str(bid) if bid is not None else None
            event["testnet_ask"] = str(ask) if ask is not None else None
            break
    return events, seq


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.check or args.execute:
        if args.env_file.exists():
            try:
                loaded = load_env_file(args.env_file)
            except OSError as exc:
                print(f"ENV_FILE_ERROR: {exc}")
                return 1
            if loaded:
                _log(f"loaded {loaded} testnet credential name(s) from {args.env_file}")
    if args.check:
        return run_check(args)

    spec = v3_specs()["mean_reversion_v3"]
    if args.entry_z is not None:
        exit_z = float(spec.params.get("exit_z", 0.0))
        if not (args.entry_z > exit_z >= 0):
            print(f"CONFIG_ERROR: --entry-z must be > exit_z ({exit_z})")
            return 1
    target_kwargs = {"entry_z": args.entry_z} if args.entry_z is not None else {}
    dec_minutes = args.decision_minutes

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = args.out_dir or ROOT / "reports" / "generated" / f"maker-testnet-{stamp}"
    if out_dir.exists():
        print(f"OUT_DIR_EXISTS: {out_dir}")
        return 1
    out_dir.mkdir(parents=True)

    execute = args.execute
    mode = (
        "TESTNET-MAKER (REAL orders on Spot Testnet; fake funds; no mainnet path)"
        if execute
        else "DRY-RUN (paper simulator; no orders, no credentials)"
    )
    warmup_1m = args.warmup_hours * 60
    max_polls = max(0, int(args.hours * 60 * 60 / args.poll_seconds))
    config = {
        "mode": mode,
        "session_kind": (
            "fill-probe (lowered entry threshold; instrumentation only, not strategy evidence)"
            if args.entry_z is not None
            else "candidate-maker (venue fill mechanics)"
        ),
        "created_at": datetime.now(UTC).isoformat(),
        "rules_frozen": True,
        "venue": TESTNET_BASE_URL if execute else "none (dry-run)",
        "instrument": args.instrument,
        "decision_timeframe_minutes": dec_minutes,
        "duration_hours": args.hours,
        "warmup_hours": args.warmup_hours,
        "poll_seconds": args.poll_seconds,
        "max_rest_bars": args.max_rest_bars,
        "offset_bps": args.offset_bps,
        "target_notional": args.notional,
        "max_order_notional": args.max_order_notional,
        "strategy": {
            "name": spec.name,
            "version": spec.version,
            "spec_hash": spec.spec_hash,
            "params": {**spec.params, **target_kwargs},
        },
        "price_basis": (
            "testnet best bid/ask (join queue); mainnet close recorded for divergence"
            if execute
            else "mainnet bar close"
        ),
        "risk_gateway": "applied to every order",
        "position_basis": (
            "session-local fills only; pre-existing testnet balances untouched"
            if execute
            else "simulated"
        ),
        "credentials_source": (
            "environment or local .env (loaded into env; values never logged)"
            if execute
            else "none"
        ),
        "live_trading": "DISABLED (no mainnet adapter; testnet fake funds only)",
    }
    (out_dir / "session_config.json").write_text(json.dumps(config, indent=2))

    events_fh = (out_dir / "events.jsonl").open("w", encoding="utf-8")
    fills_fh = (out_dir / "fills.jsonl").open("w", encoding="utf-8")

    def emit(events: list[dict], phase: str) -> None:
        for event in events:
            _write_event(events_fh, event, phase)
            if event.get("type") == "fill":
                fills_fh.write(json.dumps({**event, "phase": phase}) + "\n")
        events_fh.flush()
        fills_fh.flush()

    client: BinanceTestnetClient | None = None
    rules: SymbolRules | None = None
    runner: TestnetOrderRunner | None = None
    base_quantity: Decimal | None = None
    engine: MakerEngine | None = None
    gateway = _build_risk(args)
    state = PortfolioState(
        day_start_equity=QUOTE_EQUITY,
        peak_equity=QUOTE_EQUITY,
        current_equity=QUOTE_EQUITY,
    )
    divergence_bps: list[float] = []
    decision_count = 0
    live_decision_count = 0
    live_nonzero_decisions = 0
    seq = 0
    venue_base_start: Decimal | None = None
    venue_base_end: Decimal | None = None
    exit_code = 0
    fault = ""
    aborted = False
    cleanup_ok: bool | None = None
    bar_index = -1
    received = 0
    last_time_sync = 0.0

    try:
        if execute:
            client = build_client(args)
            rules = parse_symbol_rules(client.exchange_info(args.instrument), args.instrument)
            stale = stale_session_orders(client, args.instrument)
            if stale:
                if not args.cancel_stale:
                    raise TestnetError(
                        f"{len(stale)} pre-existing {CLIENT_ID_PREFIX}orders on {args.instrument}; "
                        "rerun with --cancel-stale after confirming no other session is active"
                    )
                for order in stale:
                    _retry(
                        lambda o=order: client.cancel_order(
                            args.instrument, client_order_id=o["clientOrderId"]
                        ),
                        label="cancel stale order",
                    )
                    _log(f"cancelled stale order {order['clientOrderId']}")
            book = client.book_ticker(args.instrument)
            bid, ask = Decimal(book["bidPrice"]), Decimal(book["askPrice"])
            if bid <= 0 or ask <= 0 or ask < bid:
                raise TestnetError(
                    f"invalid testnet book for {args.instrument}: bid={bid} ask={ask}"
                )
            account = client.account()
            if not account.get("canTrade", False):
                raise TestnetError("testnet account canTrade=false")
            account_balances = {
                row["asset"]: Decimal(str(row.get("free", "0")))
                + Decimal(str(row.get("locked", "0")))
                for row in account.get("balances", [])
            }
            venue_base_start = account_balances.get(rules.base_asset, Decimal("0"))
            _log(
                f"testnet balance: {venue_base_start} {rules.base_asset} "
                "(strategy position starts flat; session fills tracked only)"
            )
            base_quantity = rules.quantize_quantity(
                Decimal(str(args.notional)) / ((bid + ask) / 2)
            )
            rules.validate_notional(base_quantity, (bid + ask) / 2)
            runner = TestnetOrderRunner(
                client=client,
                symbol=args.instrument,
                max_rest_bars=args.max_rest_bars,
            )
            _log(
                f"execute mode: base_quantity={base_quantity} "
                f"(≈{base_quantity * ((bid + ask) / 2)} quote per unit)"
            )
            last_time_sync = time.monotonic()
        else:
            engine = MakerEngine(costs=MAKER_BASE, instrument=args.instrument)

        feed = PollingBarSource(
            config=PollingFeedConfig(
                instrument=args.instrument,
                poll_seconds=args.poll_seconds,
                max_polls=max_polls,
                warmup_bars=warmup_1m,
                max_idle_polls=args.max_idle_polls,
            )
        )
        decision_bars: list = []
        current_members: list = []
        current_key: int | None = None
        current_target = 0
        fills_seen = 0

        for bar in feed:
            received += 1
            bar_index += 1
            phase = "warmup" if received <= warmup_1m else "live"
            if execute and client is not None and phase == "live":
                if time.monotonic() - last_time_sync >= 600:
                    _retry(lambda: client.sync_time(), label="time sync")
                    last_time_sync = time.monotonic()
            if execute and runner is not None and phase == "live":
                try:
                    emit(
                        _retry(
                            lambda ts=bar.ts, idx=bar_index: runner.sync(ts, idx),
                            label="order sync",
                        ),
                        phase,
                    )
                except TestnetError as exc:
                    gateway.kill_switch.engage(f"order sync failed: {exc}")
                    raise
                if runner.guard_tripped:
                    gateway.kill_switch.engage(runner.guard_tripped)
                    raise TestnetError(f"order guard tripped: {runner.guard_tripped}")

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
                    if current_target != 0:
                        decision_count += 1
                        if phase == "live":
                            live_nonzero_decisions += 1
                    if phase == "live":
                        live_decision_count += 1
                    emit(
                        [
                            {
                                "type": "decision",
                                "ts": bucket.ts.isoformat(),
                                "close": str(bucket.close),
                                "target": current_target,
                            }
                        ],
                        phase,
                    )
                    if phase == "live":
                        if execute and runner is not None and rules is not None:
                            assert base_quantity is not None
                            bid = ask = None
                            try:
                                book = _retry(
                                    lambda: client.book_ticker(args.instrument),
                                    label="book ticker",
                                )
                                bid, ask = Decimal(book["bidPrice"]), Decimal(book["askPrice"])
                                if bid <= 0 or ask <= 0 or ask < bid:
                                    raise TestnetError(
                                        f"invalid testnet book for {args.instrument}: "
                                        f"bid={bid} ask={ask}"
                                    )
                            except TestnetError as exc:
                                gateway.kill_switch.engage(f"book ticker failed: {exc}")
                                raise
                            mid = (bid + ask) / 2 if bid and ask else bucket.close
                            if bucket.close > 0:
                                divergence_bps.append(
                                    float((mid - bucket.close) / bucket.close * Decimal("10000"))
                                )
                            state.positions_notional[args.instrument] = (
                                runner.position * mid
                            )
                            events, seq = _manage_execution(
                                runner=runner,
                                rules=rules,
                                gateway=gateway,
                                state=state,
                                target=current_target,
                                base_quantity=base_quantity,
                                bar_ts=bar.ts,
                                bar_index=bar_index,
                                bucket_ts=bucket.ts,
                                seq=seq,
                                args=args,
                                bid=bid,
                                ask=ask,
                                fallback_close=bucket.close,
                                available_base=(
                                    venue_base_start + runner.position
                                    if venue_base_start is not None
                                    else None
                                ),
                            )
                            emit(events, phase)
                        elif engine is not None:
                            if base_quantity is None:
                                base_quantity = Decimal(
                                    str(round(float(Decimal(str(args.notional)) / bucket.close), 8))
                                )
                                engine.base_quantity = base_quantity
                            _log(f"dry-run decision target={current_target} (simulated)")
                current_key = key
                current_members = []
            current_members.append(bar)

            if engine is not None:
                if base_quantity is None:
                    base_quantity = Decimal(
                        str(round(float(Decimal(str(args.notional)) / bar.close), 8))
                    )
                    engine.base_quantity = base_quantity
                posted_before = engine.orders_posted
                engine.on_bar(bar, current_target)
                if engine.orders_posted > posted_before and engine.resting is not None:
                    emit(
                        [
                            {
                                "type": "would_place",
                                "ts": bar.ts.isoformat(),
                                "side": engine.resting.side,
                                "quantity": str(engine.resting.quantity),
                                "limit_price": str(engine.resting.limit_price),
                            }
                        ],
                        phase,
                    )
                while fills_seen < len(engine.ledger.fills):
                    fill = engine.ledger.fills[fills_seen]
                    emit(
                        [
                            {
                                "type": "fill",
                                "ts": fill.ts.isoformat(),
                                "side": fill.side,
                                "quantity": str(fill.quantity),
                                "price": str(fill.price),
                                "fee": str(fill.fee),
                                "simulated": True,
                            }
                        ],
                        phase,
                    )
                    fills_seen += 1
    except KeyboardInterrupt:
        aborted = True
        exit_code = 130
        fault = "owner abort (signal)"
    except FeedIntegrityError as exc:
        exit_code = 3
        fault = f"feed integrity: {exc}"
    except TestnetCredentialsError as exc:
        exit_code = 2 if received == 0 else 3
        fault = str(exc)
    except (TestnetError, urllib.error.URLError, OSError) as exc:
        exit_code = 2 if received == 0 else 3
        fault = str(exc)
    except ValueError as exc:
        exit_code = 3 if received else 1
        fault = f"strategy/config error: {exc}"
    finally:
        if runner is not None and runner.resting is not None:
            try:
                events = _retry(
                    lambda: runner.cancel(
                        datetime.now(UTC), reason="session_end", bar_index=bar_index
                    ),
                    label="cleanup cancel",
                )
                emit(events, "live")
                cleanup_ok = runner.resting is None
            except TestnetError as exc:
                cleanup_ok = False
                fault = (fault + "; " if fault else "") + f"cleanup cancel failed: {exc}"
                if exit_code == 0:
                    exit_code = 3
        elif runner is not None:
            cleanup_ok = True
        elif not execute:
            cleanup_ok = True
        if execute and client is not None and rules is not None:
            try:
                account = _retry(
                    lambda: client.account(), attempts=2, label="account snapshot"
                )
                balances = {
                    row["asset"]: Decimal(str(row.get("free", "0")))
                    + Decimal(str(row.get("locked", "0")))
                    for row in account.get("balances", [])
                }
                venue_base_end = balances.get(rules.base_asset, Decimal("0"))
            except TestnetError:
                pass
        events_fh.close()
        fills_fh.close()

        latency = percentiles(feed.poll_latencies) if "feed" in locals() else {}
        result = {
            "session_config": str(out_dir / "session_config.json"),
            "mode": mode,
            "testnet_base_url": TESTNET_BASE_URL if execute else None,
            "exit_code": exit_code,
            "aborted": aborted,
            "fault": fault or None,
            "cleanup_ok": cleanup_ok,
            "bars_received_1m": received,
            "polls": max(0, len(feed.poll_latencies) - 1) if "feed" in locals() else 0,
            "feed_latency_s": latency,
            "feed_incidents": list(feed.incidents) if "feed" in locals() else [],
            "decision_buckets_completed": len(decision_bars) if "decision_bars" in locals() else 0,
            "decisions_nonzero_target": decision_count,
            "live_decisions": live_decision_count,
            "live_nonzero_decisions": live_nonzero_decisions,
            "price_basis_divergence_bps": {
                "n": len(divergence_bps),
                **percentiles(divergence_bps),
            }
            if divergence_bps
            else {"n": 0},
            "live_phase": {
                "orders_posted": runner.stats.orders_posted if runner else 0,
                "orders_fully_filled": runner.stats.orders_fully_filled if runner else 0,
                "orders_canceled": runner.stats.orders_canceled if runner else 0,
                "orders_expired": runner.stats.orders_expired if runner else 0,
                "fills": runner.stats.fills if runner else 0,
            },
            "venue_truth": runner.summary() if runner else None,
            "venue_base_balance": {
                "asset": rules.base_asset if rules is not None else None,
                "start": str(venue_base_start) if venue_base_start is not None else None,
                "end": str(venue_base_end) if venue_base_end is not None else None,
                "note": "strategy position tracks this session's fills only",
            },
            "dry_run_simulator": (
                {
                    "orders_posted": engine.orders_posted,
                    "orders_fully_filled": engine.orders_fully_filled,
                    "orders_expired": engine.orders_expired,
                    "fills": len(engine.ledger.fills),
                    "realized_pnl": str(engine.result().sim.realized_pnl),
                }
                if engine is not None
                else None
            ),
            "risk_gateway": {
                "approved": sum(1 for d in gateway.decisions if d.approved),
                "rejected": sum(1 for d in gateway.decisions if d.rejected),
                "rejection_reasons": [
                    reason for d in gateway.decisions if d.rejected for reason in d.reasons
                ],
                "kill_switch_engaged": gateway.kill_switch.engaged,
                "kill_switch_reason": gateway.kill_switch.reason or None,
            },
            "live_trading": "DISABLED (testnet fake funds only; no mainnet path)",
        }
        (out_dir / "session_result.json").write_text(json.dumps(result, indent=2))
        incidents = list(feed.incidents) if "feed" in locals() else []
        if fault:
            incidents.append(f"fault: {fault}")
        (out_dir / "incident_log.txt").write_text(
            "\n".join(incidents) if incidents else "no incidents recorded\n",
            encoding="utf-8",
        )
        lines = [
            (
                "TESTNET MAKER SESSION (fake funds; not live trading)"
                if execute
                else "DRY-RUN SESSION"
            ),
            f"mode: {mode}",
            f"instrument: {args.instrument}",
            f"exit_code: {exit_code}  aborted: {aborted}  cleanup_ok: {cleanup_ok}",
            f"fault: {fault or 'none'}",
            f"bars_1m: {received}  decision_buckets: {result['decision_buckets_completed']}",
            f"polls: {result['polls']}  feed_incidents: {len(result['feed_incidents'])}",
            f"live_orders_posted: {result['live_phase']['orders_posted']}",
            f"live_orders_filled: {result['live_phase']['orders_fully_filled']}",
            f"live_fills: {result['live_phase']['fills']}",
            f"risk_approved: {result['risk_gateway']['approved']}  "
            f"risk_rejected: {result['risk_gateway']['rejected']}",
        ]
        if divergence_bps:
            lines.append(
                "mainnet-vs-testnet mid divergence bps: "
                f"p50 {result['price_basis_divergence_bps'].get('p50')} / "
                f"p99 {result['price_basis_divergence_bps'].get('p99')}"
            )
        (out_dir / "daily_report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"SESSION_DIR: {out_dir}")
        print("\n".join(lines))

    return exit_code


def _install_signal_handlers() -> None:
    def _terminate(signum, _frame):
        raise KeyboardInterrupt(f"signal {signum}")

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _terminate)
        except (ValueError, OSError):  # pragma: no cover - non-main thread
            pass


if __name__ == "__main__":
    _install_signal_handlers()
    sys.exit(main())
