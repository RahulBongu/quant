"""Offline tests for the Spot Testnet execution path (no network)."""

from __future__ import annotations

import hashlib
import hmac
import io
import urllib.error
import urllib.parse
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from quant_lab.execution.binance_testnet import (
    ENV_API_KEY,
    ENV_API_SECRET,
    TESTNET_BASE_URL,
    BinanceTestnetClient,
    TestnetAPIError,
    TestnetCredentialsError,
    TestnetError,
    TestnetGuardError,
    load_credentials,
    load_env_file,
    parse_symbol_rules,
    validate_base_url,
)
from quant_lab.execution.testnet_maker import (
    TestnetOrderRunner,
    stale_session_orders,
)

TS0 = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
TS1 = datetime(2026, 12, 8, 14, 1, tzinfo=UTC)

EXCHANGE_INFO = {
    "symbols": [
        {
            "symbol": "BTCUSDT",
            "baseAsset": "BTC",
            "quoteAsset": "USDT",
            "filters": [
                {
                    "filterType": "LOT_SIZE",
                    "minQty": "0.00001000",
                    "maxQty": "9000.00000000",
                    "stepSize": "0.00001000",
                },
                {
                    "filterType": "PRICE_FILTER",
                    "minPrice": "0.01000000",
                    "maxPrice": "1000000.00000000",
                    "tickSize": "0.01000000",
                },
                {"filterType": "NOTIONAL", "minNotional": "5.00000000"},
            ],
        }
    ]
}


class _Response:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class CapturingOpener:
    def __init__(self, body: bytes = b'{"ok": true}') -> None:
        self.body = body
        self.urls: list[str] = []
        self.headers: list[dict] = []

    def __call__(self, request, timeout):
        self.urls.append(request.full_url)
        self.headers.append(dict(request.header_items()))
        return _Response(self.body)


def make_client(opener=None, key="test-key", secret="test-secret") -> BinanceTestnetClient:
    return BinanceTestnetClient(key, secret, opener=opener or CapturingOpener())


# -- guards and credentials -------------------------------------------------


def test_base_url_guard_accepts_only_testnet() -> None:
    assert validate_base_url(TESTNET_BASE_URL) == TESTNET_BASE_URL
    assert validate_base_url(TESTNET_BASE_URL + "/") == TESTNET_BASE_URL
    for bad in (
        "https://api.binance.com",
        "https://testnet.binance.vision.evil.example",
        "http://testnet.binance.vision",
        "https://testnet.binance.vision:8443",
        "https://example.com/testnet.binance.vision",
    ):
        with pytest.raises(TestnetGuardError):
            validate_base_url(bad)


def test_client_construction_rejects_mainnet() -> None:
    with pytest.raises(TestnetGuardError):
        BinanceTestnetClient("k", "s", base_url="https://api.binance.com")


def test_credentials_from_env_only() -> None:
    key, secret = load_credentials({ENV_API_KEY: " key ", ENV_API_SECRET: " secret "})
    assert (key, secret) == ("key", "secret")
    with pytest.raises(TestnetCredentialsError) as exc:
        load_credentials({ENV_API_KEY: "key"})
    assert ENV_API_SECRET in str(exc.value)
    assert "key" in str(exc.value)  # env var name, not the secret value


def test_client_repr_redacts_key() -> None:
    client = make_client(key="super-secret-key")
    assert "super-secret-key" not in repr(client)
    assert "<redacted>" in repr(client)


def test_load_env_file_is_scoped_to_testnet_names(tmp_path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# local only\n"
        f"{ENV_API_KEY}=key-value\n"
        f'{ENV_API_SECRET}=\"secret-value\"\n'
        "PATH=/tmp/evil\n"
        "OTHER=1\n",
        encoding="utf-8",
    )
    env: dict[str, str] = {}
    assert load_env_file(env_file, env) == 2
    assert env == {ENV_API_KEY: "key-value", ENV_API_SECRET: "secret-value"}

    env_file.write_text(f"{ENV_API_KEY}=from-file\n{ENV_API_SECRET}=secret\n")
    existing = {ENV_API_KEY: "from-process"}
    assert load_env_file(env_file, existing) == 1
    assert existing[ENV_API_KEY] == "from-process"
    assert existing[ENV_API_SECRET] == "secret"


def test_from_env_requires_both_names() -> None:
    with pytest.raises(TestnetCredentialsError):
        BinanceTestnetClient.from_env({})


# -- signing ----------------------------------------------------------------


def test_signed_request_signature_and_header() -> None:
    opener = CapturingOpener(b'{"balances": []}')
    client = make_client(opener, key="api-key", secret="api-secret")
    assert client.account() == {"balances": []}
    url = opener.urls[0]
    assert url.startswith(TESTNET_BASE_URL + "/api/v3/account?")
    assert "api-secret" not in url
    assert opener.headers[0]["X-mbx-apikey"] == "api-key"
    query = urllib.parse.urlparse(url).query
    parts = urllib.parse.parse_qsl(query, keep_blank_values=True)
    signature = dict(parts)["signature"]
    unsigned = urllib.parse.urlencode(
        [(k, v) for k, v in parts if k != "signature"],
        quote_via=urllib.parse.quote,
    )
    expected = hmac.new(b"api-secret", unsigned.encode(), hashlib.sha256).hexdigest()
    assert signature == expected
    assert "timestamp" in dict(parts)
    assert "recvWindow" in dict(parts)


def test_public_request_has_no_api_key_header() -> None:
    opener = CapturingOpener(b'{"serverTime": 1}')
    client = make_client(opener)
    client.server_time()
    assert "X-mbx-apikey" not in opener.headers[0]
    assert "signature" not in opener.urls[0]


def test_api_error_mapping_does_not_leak_secret() -> None:
    def failing_opener(request, timeout):
        body = io.BytesIO(b'{"code": -2010, "msg": "Duplicate order sent."}')
        raise urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, body)

    client = make_client(failing_opener, secret="do-not-leak")
    with pytest.raises(TestnetAPIError) as exc:
        client.account()
    assert exc.value.code == -2010
    assert "Duplicate order sent" in str(exc.value)
    assert "do-not-leak" not in str(exc.value)


def test_transport_failure_wrapped() -> None:
    def failing_opener(request, timeout):
        raise urllib.error.URLError("boom")

    client = make_client(failing_opener)
    with pytest.raises(Exception) as exc:
        client.server_time()
    assert "testnet request failed" in str(exc.value)


# -- symbol filters ---------------------------------------------------------


def test_parse_symbol_rules_and_quantization() -> None:
    rules = parse_symbol_rules(EXCHANGE_INFO, "BTCUSDT")
    assert rules.base_asset == "BTC"
    assert rules.quote_asset == "USDT"
    assert rules.min_notional == Decimal("5")
    assert rules.quantize_quantity(Decimal("0.00056789")) == Decimal("0.00056")
    assert rules.quantize_price(Decimal("100.019"), "BUY") == Decimal("100.01")
    assert rules.quantize_price(Decimal("100.011"), "SELL") == Decimal("100.02")
    rules.validate_notional(Decimal("0.1"), Decimal("100"))
    with pytest.raises(ValueError):
        rules.validate_notional(Decimal("0.001"), Decimal("1"))
    with pytest.raises(ValueError):
        rules.quantize_quantity(Decimal("0.000001"))
    with pytest.raises(TestnetError):
        parse_symbol_rules(EXCHANGE_INFO, "ETHUSDT")


# -- runner lifecycle -------------------------------------------------------


def order_payload(
    *,
    status: str = "NEW",
    executed: str = "0",
    cum_quote: str = "0",
    order_id: int = 11,
    update_time: int | None = 1_766_000_000_000,
) -> dict:
    payload = {
        "orderId": order_id,
        "status": status,
        "executedQty": executed,
        "cummulativeQuoteQty": cum_quote,
    }
    if update_time is not None:
        payload["updateTime"] = update_time
    return payload


class FakeClient:
    def __init__(self, *, place_error: Exception | None = None) -> None:
        self.place_error = place_error
        self.placed: list[dict] = []
        self.get_responses: list[dict] = []
        self.cancel_error: Exception | None = None
        self.get_error: Exception | None = None
        self.open: list[dict] = []

    def place_limit_order(self, **kwargs):
        if self.place_error is not None:
            raise self.place_error
        self.placed.append(kwargs)
        return order_payload()

    def get_order(self, symbol, *, client_order_id=None, order_id=None):
        if self.get_error is not None:
            raise self.get_error
        return self.get_responses.pop(0)

    def cancel_order(self, symbol, *, client_order_id=None, order_id=None):
        if self.cancel_error is not None:
            raise self.cancel_error
        return {"status": "CANCELED"}

    def open_orders(self, symbol=None):
        return self.open


def new_runner(client: FakeClient, *, max_rest_bars: int = 60) -> TestnetOrderRunner:
    return TestnetOrderRunner(client=client, symbol="BTCUSDT", max_rest_bars=max_rest_bars)


def test_runner_fills_come_from_venue_truth() -> None:
    client = FakeClient()
    client.get_responses = [
        order_payload(status="PARTIALLY_FILLED", executed="0.4", cum_quote="40"),
        order_payload(status="FILLED", executed="1", cum_quote="100"),
    ]
    runner = new_runner(client)
    events = runner.place(
        side="BUY",
        limit_price=Decimal("100"),
        quantity=Decimal("1"),
        ts=TS0,
        bar_index=0,
        client_order_id="ql-1",
    )
    assert events[0]["type"] == "order_placed"
    assert runner.position == 0
    assert client.placed[0]["quantity"] == Decimal("1")

    runner.sync(TS1, 1)
    assert runner.position == Decimal("0.4")
    assert runner.stats.fills == 1

    events = runner.sync(TS1, 2)
    assert runner.position == Decimal("1")
    assert runner.stats.orders_fully_filled == 1
    assert runner.stats.fills == 2
    assert runner.resting is None
    fill = next(e for e in events if e["type"] == "fill")
    assert Decimal(fill["price"]) == Decimal("100")


def test_runner_sell_fill_reduces_position() -> None:
    client = FakeClient()
    client.get_responses = [order_payload(status="FILLED", executed="1", cum_quote="99")]
    runner = new_runner(client)
    runner.place(
        side="SELL",
        limit_price=Decimal("99"),
        quantity=Decimal("1"),
        ts=TS0,
        bar_index=0,
        client_order_id="ql-sell",
    )
    runner.sync(TS1, 1)
    assert runner.position == Decimal("-1")


def test_runner_expiry_cancels_after_max_rest_bars() -> None:
    client = FakeClient()
    client.get_responses = [order_payload(), order_payload()]
    runner = new_runner(client, max_rest_bars=2)
    runner.place(
        side="BUY",
        limit_price=Decimal("100"),
        quantity=Decimal("1"),
        ts=TS0,
        bar_index=0,
        client_order_id="ql-exp",
    )
    events = runner.sync(TS1, 2)
    assert runner.resting is None
    assert runner.stats.orders_canceled == 1
    assert runner.stats.orders_expired == 1
    assert any(e["type"] == "order_canceled" and e["reason"] == "expired" for e in events)


def test_runner_duplicate_client_id_adopts_existing_order() -> None:
    client = FakeClient(place_error=TestnetAPIError(-2010, "Duplicate order sent."))
    client.get_responses = [order_payload()]
    runner = new_runner(client)
    events = runner.place(
        side="BUY",
        limit_price=Decimal("100"),
        quantity=Decimal("1"),
        ts=TS0,
        bar_index=0,
        client_order_id="ql-dup",
    )
    assert any(e["type"] == "order_adopted" for e in events)
    assert runner.stats.orders_posted == 1
    assert runner.resting is not None


def test_runner_lost_order_trips_guard() -> None:
    client = FakeClient()
    client.get_responses = [order_payload()]
    runner = new_runner(client)
    runner.place(
        side="BUY",
        limit_price=Decimal("100"),
        quantity=Decimal("1"),
        ts=TS0,
        bar_index=0,
        client_order_id="ql-lost",
    )
    client.cancel_error = TestnetAPIError(-2011, "Unknown order sent.")
    client.get_error = TestnetAPIError(-2011, "Unknown order sent.")
    events = runner.cancel(TS1, reason="session_end", bar_index=1)
    assert runner.guard_tripped == "order_lost"
    assert runner.resting is None
    assert events[0]["type"] == "order_lost"


def test_stale_orders_filter_only_lab_prefix() -> None:
    client = FakeClient()
    client.open = [
        {"clientOrderId": "ql-123-001"},
        {"clientOrderId": "someone-else"},
        {"clientOrderId": "ql-999-002"},
    ]
    stale = stale_session_orders(client, "BTCUSDT")
    assert [o["clientOrderId"] for o in stale] == ["ql-123-001", "ql-999-002"]
