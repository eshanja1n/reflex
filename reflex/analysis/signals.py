import logging

log = logging.getLogger(__name__)


class SignalDetector:
    """Monitors real-time price changes from leader markets and fires trade signals."""

    def __init__(self, pairs: list[dict], threshold_delta: float = 0.03):
        self.threshold = threshold_delta
        # Build lookup: leader_ticker -> [pair info]
        self.leader_map: dict[str, list[dict]] = {}
        for p in pairs:
            self.leader_map.setdefault(p["leader"], []).append(p)

    def on_price_update(self, ticker: str, new_mid: float,
                        delta: float, timestamp: str) -> list[dict]:
        """Called on every price tick. Returns trade signals if the leader moved enough.

        Each signal: {follower, direction, implied_move, confidence, leader, leader_delta}
        """
        if ticker not in self.leader_map:
            return []

        if abs(delta) < self.threshold:
            return []

        signals = []
        for pair in self.leader_map[ticker]:
            corr = pair["correlation"]

            # Direction: positive correlation means follower should move in same direction
            if (delta > 0 and corr > 0) or (delta < 0 and corr < 0):
                direction = "yes"  # expect follower price to go up
            else:
                direction = "no"  # expect follower price to go down

            implied_move = delta * abs(corr)
            # Confidence based on correlation strength and Granger p-value
            granger_p = pair.get("granger_p", 1.0)
            confidence = min(abs(corr), 1.0) * (1.0 - min(granger_p, 1.0))

            if confidence < 0.05:
                continue

            signal = {
                "follower": pair["follower"],
                "direction": direction,
                "implied_move": implied_move,
                "confidence": confidence,
                "leader": ticker,
                "leader_delta": delta,
                "correlation": corr,
                "lag_seconds": pair.get("lag_seconds", 0),
                "timestamp": timestamp,
            }
            signals.append(signal)
            log.info(
                f"SIGNAL: {ticker} moved {delta:+.4f} -> "
                f"{pair['follower']} implied {direction} move of {implied_move:.4f} "
                f"(confidence={confidence:.3f})"
            )

        return signals
