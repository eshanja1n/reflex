import logging

from reflex.client.rest import KalshiRest
from reflex.data.db import Database
from reflex.trading.risk import RiskManager

log = logging.getLogger(__name__)


class Executor:
    """Places orders on Kalshi, enforcing risk controls and logging trades."""

    def __init__(self, rest: KalshiRest, risk: RiskManager, db: Database, dry_run: bool = False):
        self.rest = rest
        self.risk = risk
        self.db = db
        self.dry_run = dry_run

    def execute(self, order_params: dict) -> dict | None:
        """Attempt to place an order. Returns order result or None if blocked/failed."""
        allowed, reason = self.risk.check(order_params)
        if not allowed:
            log.info(f"BLOCKED {order_params['ticker']}: {reason}")
            return None

        signal = order_params.get("signal", {})

        if self.dry_run:
            log.info(
                f"DRY RUN: {order_params['action']} {order_params['count']}x "
                f"{order_params['side']} {order_params['ticker']} "
                f"@ {order_params.get('yes_price') or order_params.get('no_price')}c "
                f"(edge={order_params.get('edge', 0):+.4f})"
            )
            self.db.insert_trade(
                ticker=order_params["ticker"],
                side=order_params["side"],
                action=order_params["action"],
                price=order_params.get("yes_price") or order_params.get("no_price") or 0,
                count=order_params["count"],
                order_id="DRY_RUN",
                signal_ticker=signal.get("leader", ""),
                edge_at_entry=order_params.get("edge", 0),
            )
            self.risk.record_trade(order_params["ticker"])
            return {"dry_run": True, **order_params}

        try:
            result = self.rest.create_order(
                ticker=order_params["ticker"],
                side=order_params["side"],
                action=order_params["action"],
                count=order_params["count"],
                order_type=order_params.get("order_type", "limit"),
                yes_price=order_params.get("yes_price"),
                no_price=order_params.get("no_price"),
            )

            order_id = ""
            if isinstance(result, dict):
                order_id = result.get("order_id", result.get("order", {}).get("order_id", ""))
            elif hasattr(result, "order"):
                order_id = getattr(result.order, "order_id", "")

            self.risk.record_trade(order_params["ticker"])
            self.db.insert_trade(
                ticker=order_params["ticker"],
                side=order_params["side"],
                action=order_params["action"],
                price=order_params.get("yes_price") or order_params.get("no_price") or 0,
                count=order_params["count"],
                order_id=order_id,
                signal_ticker=signal.get("leader", ""),
                edge_at_entry=order_params.get("edge", 0),
            )

            log.info(f"ORDER PLACED: {order_id} — {order_params['action']} {order_params['count']}x {order_params['side']} {order_params['ticker']}")
            return result

        except Exception as e:
            log.error(f"ORDER FAILED for {order_params['ticker']}: {e}")
            return None
