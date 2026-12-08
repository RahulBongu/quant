"""Binance Spot Testnet execution client (fake funds only).

Hard guards, in order of severity:

- The base URL must be exactly ``https://testnet.binance.vision``. Mainnet
  hosts are rejected before any request is built, so this module cannot
  reach a real-money venue even if misconfigured.
- Credentials are read from environment variables only; they are never
  written to disk, logged, or included in exception messages.
- This is NOT live trading. Testnet balances are worthless and fills are
  instrumentation evidence about order mechanics, not strategy/PnL evidence.

Requests are signed with HMAC-SHA256 (stdlib only). The HTTP opener is
injectable so tests never touch the network.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Any

TESTNET_BASE_URL = "https://testnet.binance.vision"
_TESTNET_HOST = "testnet.binance.vision"
ENV_API_KEY = "QUANT_LAB_BINANCE_TESTNET_API_KEY"
ENV_API_SECRET = "QUANT_LAB_BINANCE_TESTNET_API_SECRET"

Opener = Callable[[urllib.request.Request, float], Any]


class TestnetError(RuntimeError):
    """Base error for testnet transport/configuration failures."""

    __test__ = False


class TestnetGuardError(TestnetError):
    """Attempted to use a non-testnet venue or unsafe configuration."""


class TestnetCredentialsError(TestnetError):
    """Missing or malformed testnet credentials."""


class TestnetAPIError(TestnetError):
    """Venue returned an error object; never contains credentials."""

    def __init__(self, code: int | str, msg: str, status: int | None = None) -> None:
        self.code = code
        self.msg = msg
        self.status = status
        super().__init__(f"testnet API error {code}: {msg} (HTTP {status})")


def validate_base_url(base_url: str) -> str:
    """Return the normalized URL or raise unless it is the Spot Testnet."""
    parsed = urllib.parse.urlparse(base_url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != _TESTNET_HOST
        or parsed.port not in (None, 443)
    ):
        raise TestnetGuardError(
            f"refusing non-testnet base URL {base_url!r}; "
            f"only {TESTNET_BASE_URL!r} is permitted"
        )
    return base_url.rstrip("/")


def load_credentials(environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    """Read testnet key/secret from the environment (never from files)."""
    env = os.environ if environ is None else environ
    key = (env.get(ENV_API_KEY) or "").strip()
    secret = (env.get(ENV_API_SECRET) or "").strip()
    missing = [name for name, value in ((ENV_API_KEY, key), (ENV_API_SECRET, secret)) if not value]
    if missing:
        raise TestnetCredentialsError(
            "missing testnet credentials: set "
            + ", ".join(missing)
            + " (fake-funds testnet keys only)"
        )
    return key, secret


def load_env_file(path: Path | str, environ: MutableMapping[str, str] | None = None) -> int:
    """Load ONLY the two testnet names from a local .env file.

    Existing environment values win. Other lines are ignored so a stray
    .env cannot silently reconfigure the process. Returns names loaded.
    """
    env = os.environ if environ is None else environ
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    loaded = 0
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        value = value.strip().strip('"').strip("'")
        if name not in (ENV_API_KEY, ENV_API_SECRET) or not value or env.get(name):
            continue
        env[name] = value
        loaded += 1
    return loaded


def _default_opener(req: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 (base URL is allowlisted)


def _format_decimal(value: Decimal) -> str:
    """Plain decimal string (never scientific notation)."""
    return format(value, "f")


def _parse_error_body(body: bytes) -> tuple[int | str, str]:
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        text = body.decode("utf-8", errors="replace").strip()
        return -1, text[:200] or "empty error body"
    if isinstance(data, dict):
        return data.get("code", -1), str(data.get("msg", "unknown error"))[:300]
    return -1, "unexpected error payload"


@dataclass(frozen=True)
class SymbolRules:
    """Exchange filters needed to submit a valid limit order."""

    symbol: str
    base_asset: str
    quote_asset: str
    min_qty: Decimal
    max_qty: Decimal
    step_size: Decimal
    min_price: Decimal
    max_price: Decimal
    tick_size: Decimal
    min_notional: Decimal | None

    def quantize_quantity(self, quantity: Decimal) -> Decimal:
        """Floor to LOT_SIZE step; reject outside [min_qty, max_qty]."""
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        floored = (quantity / self.step_size).to_integral_value(ROUND_FLOOR) * self.step_size
        if floored < self.min_qty:
            raise ValueError(
                f"quantity {quantity} below min_qty {self.min_qty} for {self.symbol}"
            )
        if floored > self.max_qty:
            raise ValueError(f"quantity {quantity} above max_qty {self.max_qty} for {self.symbol}")
        return floored

    def quantize_price(self, price: Decimal, side: str) -> Decimal:
        """Passive rounding: BUY floors, SELL ceilings, to PRICE_FILTER tick."""
        if price <= 0:
            raise ValueError("price must be positive")
        rounding = ROUND_FLOOR if side.upper() == "BUY" else ROUND_CEILING
        quantized = (price / self.tick_size).to_integral_value(rounding) * self.tick_size
        if quantized < self.min_price or quantized > self.max_price:
            raise ValueError(
                f"price {quantized} outside [{self.min_price}, {self.max_price}] for {self.symbol}"
            )
        return quantized

    def validate_notional(self, quantity: Decimal, price: Decimal) -> None:
        if self.min_notional is not None and quantity * price < self.min_notional:
            raise ValueError(
                f"notional {quantity * price} below min_notional {self.min_notional} "
                f"for {self.symbol}"
            )


def parse_symbol_rules(exchange_info: dict, symbol: str) -> SymbolRules:
    """Extract LOT_SIZE / PRICE_FILTER / NOTIONAL rules for one symbol."""
    entries = [s for s in exchange_info.get("symbols", []) if s.get("symbol") == symbol]
    if not entries:
        raise TestnetError(f"symbol {symbol!r} not listed in exchangeInfo")
    entry = entries[0]
    filters = {f.get("filterType"): f for f in entry.get("filters", [])}
    try:
        lot = filters["LOT_SIZE"]
        price = filters["PRICE_FILTER"]
    except KeyError as exc:  # pragma: no cover - venue schema guarantee
        raise TestnetError(f"missing filter {exc.args[0]!r} for {symbol}") from None
    notional_filter = filters.get("NOTIONAL") or filters.get("MIN_NOTIONAL") or {}
    min_notional_raw = notional_filter.get("minNotional")
    return SymbolRules(
        symbol=entry["symbol"],
        base_asset=entry.get("baseAsset", ""),
        quote_asset=entry.get("quoteAsset", ""),
        min_qty=Decimal(str(lot["minQty"])),
        max_qty=Decimal(str(lot["maxQty"])),
        step_size=Decimal(str(lot["stepSize"])),
        min_price=Decimal(str(price["minPrice"])),
        max_price=Decimal(str(price["maxPrice"])),
        tick_size=Decimal(str(price["tickSize"])),
        min_notional=Decimal(str(min_notional_raw)) if min_notional_raw is not None else None,
    )


class BinanceTestnetClient:
    """Minimal signed REST client for the Spot Testnet (fake funds)."""

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        *,
        base_url: str = TESTNET_BASE_URL,
        opener: Opener | None = None,
        timeout: float = 20.0,
        recv_window: int = 10000,
    ) -> None:
        self.base_url = validate_base_url(base_url)
        if not api_key or not api_secret:
            raise TestnetCredentialsError("testnet api key and secret are required")
        if recv_window <= 0:
            raise ValueError("recv_window must be positive")
        self._api_key = api_key.strip()
        self._api_secret = api_secret.strip()
        self._opener = opener or _default_opener
        self.timeout = timeout
        self.recv_window = recv_window
        self._time_offset_ms = 0

    def __repr__(self) -> str:  # never expose key material
        return f"BinanceTestnetClient(base_url={self.base_url!r}, api_key=<redacted>)"

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str] | None = None, **kwargs: Any
    ) -> BinanceTestnetClient:
        key, secret = load_credentials(environ)
        return cls(key, secret, **kwargs)

    def now_ms(self) -> int:
        return int(time.time() * 1000) + self._time_offset_ms

    def sync_time(self) -> int:
        """Align signed-request timestamps with venue server time."""
        payload = self._public("GET", "/api/v3/time")
        if "serverTime" not in payload:
            raise TestnetError("testnet /time response missing serverTime")
        server_ms = int(payload["serverTime"])
        self._time_offset_ms = server_ms - int(time.time() * 1000)
        return self._time_offset_ms

    def _public(self, method: str, path: str, params: dict | None = None) -> Any:
        return self._request(method, path, params or {}, signed=False)

    def _signed(self, method: str, path: str, params: dict | None = None) -> Any:
        return self._request(method, path, params or {}, signed=True)

    def _request(self, method: str, path: str, params: dict, *, signed: bool) -> Any:
        if not path.startswith("/api/v3/"):
            raise ValueError(f"unexpected API path {path!r}")
        payload = dict(params)
        if signed:
            payload["timestamp"] = self.now_ms()
            payload["recvWindow"] = self.recv_window
        query = urllib.parse.urlencode(payload, quote_via=urllib.parse.quote)
        if signed:
            signature = hmac.new(
                self._api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256
            ).hexdigest()
            query = f"{query}&signature={signature}"
        url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
        headers = {"User-Agent": "quant-lab/0.1"}
        if signed:
            headers["X-MBX-APIKEY"] = self._api_key
        request = urllib.request.Request(url, method=method, headers=headers)
        try:
            with self._opener(request, self.timeout) as response:
                status = int(getattr(response, "status", 200))
                body = response.read()
        except urllib.error.HTTPError as exc:
            code, msg = _parse_error_body(exc.read())
            raise TestnetAPIError(code, msg, status=exc.code) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TestnetError(f"testnet request failed: {type(exc).__name__}") from None
        if status >= 400:  # pragma: no cover - HTTPError normally covers this
            code, msg = _parse_error_body(body)
            raise TestnetAPIError(code, msg, status=status)
        try:
            return json.loads(body) if body else {}
        except ValueError as exc:
            raise TestnetError(f"malformed testnet JSON response: {exc}") from None

    # -- public market data -------------------------------------------------
    def server_time(self) -> dict:
        return self._public("GET", "/api/v3/time")

    def exchange_info(self, symbol: str | None = None) -> dict:
        params = {"symbol": symbol} if symbol else None
        return self._public("GET", "/api/v3/exchangeInfo", params)

    def book_ticker(self, symbol: str) -> dict:
        return self._public("GET", "/api/v3/ticker/bookTicker", {"symbol": symbol})

    # -- signed account/order endpoints ------------------------------------
    def account(self) -> dict:
        return self._signed("GET", "/api/v3/account")

    def place_limit_order(
        self,
        *,
        symbol: str,
        side: str,
        quantity: Decimal,
        price: Decimal,
        client_order_id: str,
        time_in_force: str = "GTC",
    ) -> dict:
        side = side.upper()
        if side not in ("BUY", "SELL"):
            raise ValueError(f"invalid side {side!r}")
        return self._signed(
            "POST",
            "/api/v3/order",
            {
                "symbol": symbol,
                "side": side,
                "type": "LIMIT",
                "timeInForce": time_in_force,
                "quantity": _format_decimal(quantity),
                "price": _format_decimal(price),
                "newClientOrderId": client_order_id,
            },
        )

    def get_order(
        self,
        symbol: str,
        *,
        client_order_id: str | None = None,
        order_id: int | None = None,
    ) -> dict:
        params: dict[str, Any] = {"symbol": symbol}
        if client_order_id is not None:
            params["origClientOrderId"] = client_order_id
        elif order_id is not None:
            params["orderId"] = order_id
        else:
            raise ValueError("client_order_id or order_id is required")
        return self._signed("GET", "/api/v3/order", params)

    def cancel_order(
        self,
        symbol: str,
        *,
        client_order_id: str | None = None,
        order_id: int | None = None,
    ) -> dict:
        params: dict[str, Any] = {"symbol": symbol}
        if client_order_id is not None:
            params["origClientOrderId"] = client_order_id
        elif order_id is not None:
            params["orderId"] = order_id
        else:
            raise ValueError("client_order_id or order_id is required")
        return self._signed("DELETE", "/api/v3/order", params)

    def open_orders(self, symbol: str | None = None) -> list[dict]:
        params = {"symbol": symbol} if symbol else None
        return self._signed("GET", "/api/v3/openOrders", params)

    def my_trades(self, symbol: str, limit: int = 50) -> list[dict]:
        return self._signed("GET", "/api/v3/myTrades", {"symbol": symbol, "limit": limit})
