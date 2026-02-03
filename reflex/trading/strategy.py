import logging

from reflex.client.rest import KalshiRest
from reflex.config import TradingParams
from reflex.data.db import Database

log = logging.getLogger(__name__)


class TradingStrategy:
    """Evaluates trade signals and generates order parameters when edge exceeds threshold."""

    def __init__(self, rest: KalshiRest, db: Database, config: TradingParams):
        self.rest = rest
        self.db = db
        self.config = config

    def evaluate_signal(self, signal: dict) -> dict | None:
        """Compare signal's implied price with current market price.

        Returns order parameters dict if edge exceeds threshold, else None.
        """
        follower = signal["follower"]

        try:
            book = self.rest.get_orderbook(follower)
        except Exception as e:
            log.warning(f"Could not fetch orderbook for {follower}: {e}")
            return None

        # Extract prices — handle both dict and object-style responses
        orderbook = book.get("orderbook", book) if isinstance(book, dict) else book

        if isinstance(orderbook, dict):
            yes_bids = orderbook.get("yes", [])
            no_bids = orderbook.get("no", [])
        else:
            yes_bids = getattr(orderbook, "yes", []) or []
            no_bids = getattr(orderbook, "no", []) or []

        # Get best bid/ask from orderbook
        # Kalshi orderbook: yes side has [[price, qty], ...] sorted desc
        if yes_bids and len(yes_bids) > 0:
            best_yes_bid = float(yes_bids[0][0]) / 100.0 if yes_bids[0][0] > 1 else float(yes_bids[0][0])
        else:
            best_yes_bid = 0.0

        if no_bids and len(no_bids) > 0:
            best_yes_ask = 1.0 - (float(no_bids[0][0]) / 100.0 if no_bids[0][0] > 1 else float(no_bids[0][0]))
        else:
            best_yes_ask = 1.0

        current_mid = (best_yes_bid + best_yes_ask) / 2.0

        if current_mid <= 0 or current_mid >= 1:
            log.debug(f"Skipping {follower}: invalid mid price {current_mid}")
            return None

        # Calculate implied fair price
        implied_mid = current_mid + signal["implied_move"]
        implied_mid = max(0.01, min(0.99, implied_mid))

        edge = implied_mid - current_mid

        if abs(edge) < self.config.edge_threshold:
            log.debug(f"Edge {edge:.4f} below threshold {self.config.edge_threshold} for {follower}")
            return None

        # Determine order parameters
        if edge > 0:
            # Price should go up — buy yes contracts
            side = "yes"
            action = "buy"
            # Place limit at current ask
            price_cents = int(best_yes_ask * 100)
        else:
            # Price should go down — buy no contracts
            side = "no"
            action = "buy"
            price_cents = int((1.0 - best_yes_bid) * 100)

        price_cents = max(1, min(99, price_cents))

        # Size: scale with edge magnitude and confidence
        raw_count = int(abs(edge) * signal.get("confidence", 0.5) * 200)
        count = max(1, min(raw_count, self.config.max_position_contracts))

        order_params = {
            "ticker": follower,
            "side": side,
            "action": action,
            "count": count,
            "yes_price": price_cents if side == "yes" else None,
            "no_price": price_cents if side == "no" else None,
            "order_type": self.config.order_type,
            "edge": edge,
            "signal": signal,
        }

        log.info(
            f"TRADE OPPORTUNITY: {follower} {action} {count}x {side} @ {price_cents}c "
            f"(edge={edge:+.4f}, implied={implied_mid:.4f}, current={current_mid:.4f})"
        )
        return order_params
