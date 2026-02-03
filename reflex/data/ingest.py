import logging
from datetime import datetime, timezone

from reflex.data.db import Database

log = logging.getLogger(__name__)


class PriceIngestor:
    """Receives WS ticks, writes to DB, and notifies analysis callbacks."""

    def __init__(self, db: Database, on_new_tick=None):
        self.db = db
        self.on_new_tick = on_new_tick  # callback(ticker, mid_price, delta, timestamp_str)
        self.latest: dict[str, float] = {}  # ticker -> last mid_price
        self._batch: list[tuple] = []
        self._batch_size = 50

    def handle_tick(self, msg: dict):
        # Kalshi WS wraps tick data in a 'msg' key
        if "msg" in msg and isinstance(msg["msg"], dict):
            msg = msg["msg"]
        ticker = msg.get("market_ticker", "")
        if not ticker:
            return

        # Parse price fields — the WS may send cents (int) or dollars (float/str)
        yes_bid = self._parse_price(msg, "yes_bid")
        yes_ask = self._parse_price(msg, "yes_ask")

        if yes_bid == 0 and yes_ask == 0:
            return

        mid = (yes_bid + yes_ask) / 2.0
        now = datetime.now(timezone.utc).isoformat()

        self._batch.append((ticker, now, yes_bid, yes_ask, mid))
        if len(self._batch) >= self._batch_size:
            self._flush()

        prev = self.latest.get(ticker)
        self.latest[ticker] = mid

        if self.on_new_tick and prev is not None:
            delta = mid - prev
            if abs(delta) > 0:
                self.on_new_tick(ticker, mid, delta, now)

    def _parse_price(self, msg: dict, field: str) -> float:
        """Try dollars field first, then cents field, converting as needed."""
        dollars_key = f"{field}_dollars"
        if dollars_key in msg and msg[dollars_key] is not None:
            try:
                return float(msg[dollars_key])
            except (ValueError, TypeError):
                pass
        if field in msg and msg[field] is not None:
            try:
                val = float(msg[field])
                # If value > 1, it's likely in cents — convert to dollars
                return val / 100.0 if val > 1.0 else val
            except (ValueError, TypeError):
                pass
        return 0.0

    def _flush(self):
        if self._batch:
            self.db.insert_ticks_batch(self._batch)
            self._batch.clear()

    def flush(self):
        """Flush any remaining ticks in the batch buffer."""
        self._flush()

    @property
    def tick_count(self) -> int:
        return sum(1 for _ in self.latest)
