"""Phase 0 NautilusTrader compatibility spike (v2.0.0rc10 API).

Adapted from the official v2.0.0rc10 example API patterns:
- examples/backtest/synthetic_data_pnl_test.py
- docs/tutorials/ema_cross.py

Synthetic data only. No exchange connection, no credentials, no live orders.
Exits 0 only if the backtest runs and at least one order fill is reported.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Self

from nautilus_trader.backtest import BacktestEngine
from nautilus_trader.config import BacktestEngineConfig, StrategyConfig
from nautilus_trader.core.datetime import dt_to_unix_nanos
from nautilus_trader.execution import PerContractFeeModel
from nautilus_trader.model import (
    AccountType,
    AssetClass,
    Bar,
    BarType,
    Currency,
    FuturesContract,
    InstrumentId,
    Money,
    OmsType,
    OrderSide,
    Price,
    Quantity,
    Symbol,
    TimeInForce,
    TraderId,
    Venue,
)
from nautilus_trader.trading import Strategy

USD = Currency.from_str("USD")


def create_6e_instrument(venue: Venue) -> FuturesContract:
    symbol = Symbol("6E")
    return FuturesContract(
        instrument_id=InstrumentId(symbol, venue),
        raw_symbol=symbol,
        asset_class=AssetClass.FX,
        currency=USD,
        price_precision=5,
        price_increment=Price.from_str("0.00005"),
        multiplier=Quantity.from_int(125_000),
        lot_size=Quantity.from_int(1),
        underlying="EUR/USD",
        activation_ns=0,
        expiration_ns=int(datetime(2027, 12, 17, 14, 16, tzinfo=UTC).timestamp() * 1e9),
        ts_event=0,
        ts_init=0,
        margin_init=Decimal("0.21818181812"),
        margin_maint=Decimal("0.18181818182"),
        exchange="SIM",
    )


class SpikeConfig(StrategyConfig):
    def __new__(cls, *args: Any, **kwargs: Any) -> Self:
        kwargs.pop("instrument_id", None)
        kwargs.pop("bar_type", None)
        return super().__new__(cls, *args, **kwargs)

    def __init__(self, instrument_id: InstrumentId, bar_type: BarType) -> None:
        super().__init__()
        self.instrument_id = instrument_id
        self.bar_type = bar_type


class SpikeStrategy(Strategy):
    def __init__(self, config: SpikeConfig) -> None:
        super().__init__(config)
        self._config = config
        self.bars_processed = -1

    def on_start(self) -> None:
        self.subscribe_bars(self._config.bar_type)

    def on_bar(self, bar: Bar) -> None:
        self.bars_processed += 1
        if self.portfolio.is_completely_net_flat() and self.bars_processed == 1:
            self.submit_order(
                self.order_factory.market(
                    instrument_id=self._config.instrument_id,
                    order_side=OrderSide.BUY,
                    quantity=Quantity.from_str("1"),
                    time_in_force=TimeInForce.GTC,
                )
            )
        elif not self.portfolio.is_completely_net_flat() and self.bars_processed == 7:
            self.submit_order(
                self.order_factory.market(
                    instrument_id=self._config.instrument_id,
                    order_side=OrderSide.SELL,
                    quantity=Quantity.from_str("1"),
                    time_in_force=TimeInForce.GTC,
                )
            )


def main() -> int:
    engine = BacktestEngine(
        config=BacktestEngineConfig(trader_id=TraderId.from_str("TESTER-001")),
    )
    venue = Venue("SIM")
    engine.add_venue(
        venue=venue,
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,
        base_currency=USD,
        fee_model=PerContractFeeModel(Money.from_str("2.50 USD")),
        starting_balances=[Money.from_str("1000000 USD")],
    )
    instrument = create_6e_instrument(venue)
    engine.add_instrument(instrument)

    bar_type = BarType.from_str(f"{instrument.id}-1-MINUTE-LAST-EXTERNAL")
    timestamp_base = dt_to_unix_nanos(datetime(2024, 1, 1, tzinfo=UTC))
    bars = []
    for i in range(12):
        ts = timestamp_base + i * 60_000_000_000
        bars.append(
            Bar(
                bar_type=bar_type,
                open=instrument.make_price(1.10000 + i * 0.0001),
                high=instrument.make_price(1.20000 + i * 0.0001),
                low=instrument.make_price(1.10000 + i * 0.0001),
                close=instrument.make_price(1.10000 + i * 0.0001),
                volume=Quantity.from_str("100"),
                ts_event=ts,
                ts_init=ts,
            )
        )
    engine.add_data(bars)
    engine.add_strategy(SpikeStrategy(SpikeConfig(instrument_id=instrument.id, bar_type=bar_type)))
    engine.run()

    fills_report = engine.generate_order_fills_report()
    positions_report = engine.generate_positions_report()
    print(fills_report)
    print(positions_report)
    print(engine.generate_account_report(venue=venue))
    engine.dispose()

    if len(fills_report) < 2 or len(positions_report) < 1:
        print("SPIKE_FAIL: expected >=2 fills and >=1 position row")
        return 1
    print("SPIKE_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
