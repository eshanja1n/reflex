import logging
from datetime import datetime, timezone

from reflex.client.rest import KalshiRest
from reflex.config import TradingParams

log = logging.getLogger(__name__)


class RiskManager:
    """Enforces trading risk controls: position limits, cooldowns, balance, liquidity."""

    def __init__(self, rest: KalshiRest, config: TradingParams):
        self.rest = rest
        self.config = config
        self.last_trade_time: dict[str, datetime] = {}  # ticker -> last trade time

    def check(self, order_params: dict) -> tuple[bool, str]:
        """Validate order against risk controls. Returns (allowed, reason)."""
        ticker = order_params["ticker"]

        # 1. Cooldown
        last = self.last_trade_time.get(ticker)
        if last:
            elapsed = (datetime.now(timezone.utc) - last).total_seconds()
            if elapsed < self.config.cooldown_seconds:
                remaining = self.config.cooldown_seconds - elapsed
                return False, f"cooldown: {remaining:.0f}s remaining"

        # 2. Position size
        try:
            positions = self.rest.get_positions()
            current_pos = next((p for p in positions if p.get("ticker") == ticker), None)
            if current_pos:
                existing = abs(current_pos.get("position", 0))
                if existing + order_params["count"] > self.config.max_position_contracts:
                    return False, f"position limit: {existing} + {order_params['count']} > {self.config.max_position_contracts}"
        except Exception as e:
            log.warning(f"Could not check positions: {e}")

        # 3. Balance
        try:
            balance_resp = self.rest.get_balance()
            balance_cents = balance_resp.get("balance", 0)
            price_cents = order_params.get("yes_price") or order_params.get("no_price") or 50
            cost_estimate = order_params["count"] * price_cents
            if cost_estimate > balance_cents:
                return False, f"insufficient balance: need {cost_estimate}c, have {balance_cents}c"
        except Exception as e:
            log.warning(f"Could not check balance: {e}")

        # 4. Total exposure
        try:
            positions = self.rest.get_positions()
            total_exposure = sum(
                abs(p.get("position", 0)) * p.get("market_exposure", 0)
                for p in positions
            )
            price_cents = order_params.get("yes_price") or order_params.get("no_price") or 50
            new_exposure = order_params["count"] * price_cents
            if total_exposure + new_exposure > self.config.max_total_exposure_cents:
                return False, f"total exposure limit: {total_exposure + new_exposure}c > {self.config.max_total_exposure_cents}c"
        except Exception as e:
            log.warning(f"Could not check exposure: {e}")

        return True, "ok"

    def record_trade(self, ticker: str):
        self.last_trade_time[ticker] = datetime.now(timezone.utc)
