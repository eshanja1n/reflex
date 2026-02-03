import asyncio
import json
import logging
from typing import Callable

import websockets

from reflex.client.auth import KalshiSigner

log = logging.getLogger(__name__)

WS_URL = "wss://api.elections.kalshi.com/trade-api/ws/v2"
WS_PATH = "/trade-api/ws/v2"


class KalshiWS:
    """Async WebSocket client for Kalshi real-time market data."""

    def __init__(
        self,
        signer: KalshiSigner,
        on_tick: Callable[[dict], None],
        on_orderbook: Callable[[dict], None] | None = None,
    ):
        self.signer = signer
        self.on_tick = on_tick
        self.on_orderbook = on_orderbook
        self._ws = None
        self._sub_id = 0
        self._running = False

    async def connect(self):
        headers = self.signer.sign_request("GET", WS_PATH)
        self._ws = await websockets.connect(
            WS_URL,
            additional_headers=headers,
            ping_interval=30,
            ping_timeout=10,
        )
        self._running = True
        log.info("WebSocket connected")

    async def subscribe_tickers(self, market_tickers: list[str]):
        """Subscribe to ticker_v2 for price deltas on the given markets."""
        # Kalshi WS may limit tickers per subscription; batch in groups of 50
        for i in range(0, len(market_tickers), 50):
            batch = market_tickers[i : i + 50]
            self._sub_id += 1
            msg = {
                "id": self._sub_id,
                "cmd": "subscribe",
                "params": {
                    "channels": ["ticker"],
                    "market_tickers": batch,
                },
            }
            await self._ws.send(json.dumps(msg))
            log.info(f"Subscribed to ticker for {len(batch)} markets (batch {i // 50 + 1})")

    async def subscribe_orderbook(self, market_tickers: list[str]):
        """Subscribe to orderbook_delta for the given markets."""
        for i in range(0, len(market_tickers), 50):
            batch = market_tickers[i : i + 50]
            self._sub_id += 1
            msg = {
                "id": self._sub_id,
                "cmd": "subscribe",
                "params": {
                    "channels": ["orderbook_delta"],
                    "market_tickers": batch,
                },
            }
            await self._ws.send(json.dumps(msg))
            log.info(f"Subscribed to orderbook for {len(batch)} markets")

    async def listen(self):
        """Main receive loop. Dispatches messages to callbacks."""
        try:
            async for raw in self._ws:
                if not self._running:
                    break
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                msg_type = msg.get("type", "")
                if msg_type in ("ticker", "ticker_v2"):
                    self.on_tick(msg)
                elif msg_type in ("orderbook_snapshot", "orderbook_delta"):
                    if self.on_orderbook:
                        self.on_orderbook(msg)
                elif msg_type == "error":
                    log.error(f"WS error: {msg}")
                elif msg_type == "subscribed":
                    log.debug(f"Subscription confirmed: {msg}")
        except websockets.ConnectionClosed as e:
            log.warning(f"WebSocket connection closed: {e}")
        except Exception as e:
            log.error(f"WebSocket error: {e}")

    async def run(self, market_tickers: list[str], subscribe_orderbook: bool = False):
        """Connect, subscribe, and listen. Reconnects on disconnect."""
        max_retries = 5
        retry_delay = 1.0

        for attempt in range(max_retries):
            try:
                await self.connect()
                await self.subscribe_tickers(market_tickers)
                if subscribe_orderbook:
                    await self.subscribe_orderbook(market_tickers)
                retry_delay = 1.0  # reset on successful connect
                await self.listen()
            except Exception as e:
                log.error(f"WS connection attempt {attempt + 1} failed: {e}")

            if not self._running:
                break

            wait = min(retry_delay, 30.0)
            log.info(f"Reconnecting in {wait:.1f}s...")
            await asyncio.sleep(wait)
            retry_delay *= 2

    async def close(self):
        self._running = False
        if self._ws:
            await self._ws.close()
            log.info("WebSocket closed")
