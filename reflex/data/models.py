from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Market:
    ticker: str
    event_ticker: str
    title: str
    status: str
    yes_bid: float = 0.0
    yes_ask: float = 0.0
    last_price: float = 0.0
    volume_24h: float = 0.0
    open_interest: int = 0
    close_time: datetime | None = None


@dataclass
class PriceTick:
    ticker: str
    timestamp: datetime
    yes_bid: float
    yes_ask: float
    mid_price: float


@dataclass
class MarketPair:
    leader: str
    follower: str
    correlation: float
    avg_lag_seconds: float
    granger_p_value: float


@dataclass
class TradeRecord:
    ticker: str
    side: str
    action: str
    price: float
    count: int
    order_id: str
    signal_ticker: str
    edge_at_entry: float
    timestamp: datetime | None = None
