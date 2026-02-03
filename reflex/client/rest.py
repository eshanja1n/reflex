import json
import logging
import threading
import time
import uuid

from kalshi_python_sync import Configuration, KalshiClient

from reflex.config import Config

log = logging.getLogger(__name__)


class RateLimiter:
    """Token bucket rate limiter for Kalshi API (Basic tier: 20 reads/s, 10 writes/s)."""

    def __init__(self, reads_per_sec: int = 20, writes_per_sec: int = 10):
        self._lock = threading.Lock()
        self._read_tokens = float(reads_per_sec)
        self._write_tokens = float(writes_per_sec)
        self._max_read = float(reads_per_sec)
        self._max_write = float(writes_per_sec)
        self._last_refill = time.monotonic()

    def _refill(self):
        now = time.monotonic()
        elapsed = now - self._last_refill
        self._read_tokens = min(self._max_read, self._read_tokens + elapsed * self._max_read)
        self._write_tokens = min(self._max_write, self._write_tokens + elapsed * self._max_write)
        self._last_refill = now

    def acquire_read(self):
        while True:
            with self._lock:
                self._refill()
                if self._read_tokens >= 1.0:
                    self._read_tokens -= 1.0
                    return
            time.sleep(0.05)

    def acquire_write(self):
        while True:
            with self._lock:
                self._refill()
                if self._write_tokens >= 1.0:
                    self._write_tokens -= 1.0
                    return
            time.sleep(0.1)


class KalshiRest:
    def __init__(self, config: Config):
        sdk_config = Configuration(
            host="https://api.elections.kalshi.com/trade-api/v2"
        )
        pem_text = config.auth.private_key_path.expanduser().read_text()
        sdk_config.api_key_id = config.auth.api_key_id
        sdk_config.private_key_pem = pem_text
        self.client = KalshiClient(sdk_config)
        self.limiter = RateLimiter()

    def get_active_markets(
        self,
        limit: int = 200,
        event_ticker: str | None = None,
        series_ticker: str | None = None,
    ) -> list[dict]:
        """Paginate through all open markets."""
        all_markets = []
        cursor = None
        while True:
            self.limiter.acquire_read()
            kwargs = {"status": "open", "limit": limit}
            if event_ticker:
                kwargs["event_ticker"] = event_ticker
            if series_ticker:
                kwargs["series_ticker"] = series_ticker
            if cursor:
                kwargs["cursor"] = cursor
            # Use raw response to avoid SDK Pydantic validation errors
            # on nullable fields (category, risk_limit_cents).
            raw_resp = self.client.get_markets_without_preload_content(**kwargs)
            data = json.loads(raw_resp.read())
            markets = data.get("markets", [])
            if not markets:
                break
            all_markets.extend(markets)
            cursor = data.get("cursor")
            if not cursor:
                break
        return all_markets

    def get_series_list(self, category: str | None = None) -> list[dict]:
        """Get all series, optionally filtered by category."""
        self.limiter.acquire_read()
        kwargs = {}
        if category:
            kwargs["category"] = category
        raw_resp = self.client.get_series_list_without_preload_content(**kwargs)
        data = json.loads(raw_resp.read())
        return data.get("series", [])

    def get_events(self, status: str = "open", limit: int = 200) -> list[dict]:
        """Paginate through events."""
        all_events = []
        cursor = None
        while True:
            self.limiter.acquire_read()
            kwargs = {"status": status, "limit": limit}
            if cursor:
                kwargs["cursor"] = cursor
            resp = self.client.get_events(**kwargs)
            events = resp.events if hasattr(resp, "events") else resp.get("events", [])
            if not events:
                break
            for e in events:
                all_events.append(e if isinstance(e, dict) else e.__dict__ if hasattr(e, "__dict__") else e)
            cursor = resp.cursor if hasattr(resp, "cursor") else resp.get("cursor")
            if not cursor:
                break
        return all_events

    def get_event(self, event_ticker: str, with_nested_markets: bool = True) -> dict:
        self.limiter.acquire_read()
        resp = self.client.get_event(event_ticker=event_ticker, with_nested_markets=with_nested_markets)
        return resp if isinstance(resp, dict) else resp.__dict__ if hasattr(resp, "__dict__") else resp

    def get_orderbook(self, ticker: str, depth: int = 10) -> dict:
        self.limiter.acquire_read()
        resp = self.client.get_market_orderbook(ticker=ticker, depth=depth)
        return resp if isinstance(resp, dict) else resp.__dict__ if hasattr(resp, "__dict__") else resp

    def get_balance(self) -> dict:
        self.limiter.acquire_read()
        resp = self.client.get_balance()
        return resp if isinstance(resp, dict) else resp.__dict__ if hasattr(resp, "__dict__") else resp

    def get_positions(self, event_ticker: str | None = None) -> list[dict]:
        self.limiter.acquire_read()
        kwargs = {}
        if event_ticker:
            kwargs["event_ticker"] = event_ticker
        resp = self.client.get_positions(**kwargs)
        positions = resp.market_positions if hasattr(resp, "market_positions") else resp.get("market_positions", [])
        return [p if isinstance(p, dict) else p.__dict__ for p in positions]

    def create_order(
        self,
        ticker: str,
        side: str,
        action: str,
        count: int,
        order_type: str = "limit",
        yes_price: int | None = None,
        no_price: int | None = None,
        client_order_id: str | None = None,
        time_in_force: str | None = None,
        post_only: bool = False,
    ) -> dict:
        self.limiter.acquire_write()
        if client_order_id is None:
            client_order_id = str(uuid.uuid4())

        kwargs = {
            "ticker": ticker,
            "side": side,
            "action": action,
            "count": count,
            "type": order_type,
            "client_order_id": client_order_id,
        }
        if yes_price is not None:
            kwargs["yes_price"] = yes_price
        if no_price is not None:
            kwargs["no_price"] = no_price
        if time_in_force:
            kwargs["time_in_force"] = time_in_force
        if post_only:
            kwargs["post_only"] = True

        log.info(f"Creating order: {kwargs}")
        resp = self.client.create_order(**kwargs)
        return resp if isinstance(resp, dict) else resp.__dict__ if hasattr(resp, "__dict__") else resp

    def cancel_order(self, order_id: str) -> dict:
        self.limiter.acquire_write()
        resp = self.client.cancel_order(order_id=order_id)
        return resp if isinstance(resp, dict) else resp.__dict__ if hasattr(resp, "__dict__") else resp

    def get_fills(self, ticker: str | None = None, limit: int = 100) -> list[dict]:
        self.limiter.acquire_read()
        kwargs = {"limit": limit}
        if ticker:
            kwargs["ticker"] = ticker
        resp = self.client.get_fills(**kwargs)
        fills = resp.fills if hasattr(resp, "fills") else resp.get("fills", [])
        return [f if isinstance(f, dict) else f.__dict__ for f in fills]
