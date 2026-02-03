from pathlib import Path

import yaml
from pydantic import BaseModel


class KalshiAuth(BaseModel):
    api_key_id: str
    private_key_path: Path


class TradingParams(BaseModel):
    edge_threshold: float = 0.05
    max_position_contracts: int = 50
    max_total_exposure_cents: int = 5000
    cooldown_seconds: int = 30
    min_liquidity_contracts: int = 5
    order_type: str = "limit"


class DiscoveryParams(BaseModel):
    similarity_threshold: float = 0.3
    max_markets: int = 500


class Config(BaseModel):
    auth: KalshiAuth
    trading: TradingParams = TradingParams()
    discovery: DiscoveryParams = DiscoveryParams()
    db_path: Path = Path("reflex.db")
    log_level: str = "INFO"


def load_config(path: str = "config.yaml") -> Config:
    with open(path) as f:
        raw = yaml.safe_load(f)
    return Config(**raw)
