import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS markets (
    ticker TEXT PRIMARY KEY,
    event_ticker TEXT,
    title TEXT,
    status TEXT,
    yes_bid REAL,
    yes_ask REAL,
    last_price REAL,
    volume_24h REAL,
    open_interest INTEGER DEFAULT 0,
    close_time TEXT,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS price_ticks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    yes_bid REAL,
    yes_ask REAL,
    mid_price REAL,
    FOREIGN KEY (ticker) REFERENCES markets(ticker)
);
CREATE INDEX IF NOT EXISTS idx_ticks_ticker_ts ON price_ticks(ticker, timestamp);

CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL,
    side TEXT,
    action TEXT,
    price REAL,
    count INTEGER,
    order_id TEXT,
    signal_ticker TEXT,
    edge_at_entry REAL,
    timestamp TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS market_pairs (
    leader TEXT,
    follower TEXT,
    correlation REAL,
    avg_lag_seconds REAL,
    granger_p REAL,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (leader, follower)
);
"""


class Database:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(str(path))
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    def upsert_market(self, ticker: str, event_ticker: str, title: str, status: str,
                      yes_bid: float = 0, yes_ask: float = 0, last_price: float = 0,
                      volume_24h: float = 0, open_interest: int = 0, close_time: str | None = None):
        self.conn.execute(
            """INSERT INTO markets (ticker, event_ticker, title, status, yes_bid, yes_ask,
               last_price, volume_24h, open_interest, close_time, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(ticker) DO UPDATE SET
               event_ticker=excluded.event_ticker, title=excluded.title, status=excluded.status,
               yes_bid=excluded.yes_bid, yes_ask=excluded.yes_ask, last_price=excluded.last_price,
               volume_24h=excluded.volume_24h, open_interest=excluded.open_interest,
               close_time=excluded.close_time, updated_at=CURRENT_TIMESTAMP""",
            (ticker, event_ticker, title, status, yes_bid, yes_ask, last_price,
             volume_24h, open_interest, close_time),
        )
        self.conn.commit()

    def insert_tick(self, ticker: str, timestamp: str, yes_bid: float, yes_ask: float, mid_price: float):
        self.conn.execute(
            "INSERT INTO price_ticks (ticker, timestamp, yes_bid, yes_ask, mid_price) VALUES (?, ?, ?, ?, ?)",
            (ticker, timestamp, yes_bid, yes_ask, mid_price),
        )
        self.conn.commit()

    def insert_ticks_batch(self, ticks: list[tuple]):
        """Insert multiple ticks at once. Each tuple: (ticker, timestamp, yes_bid, yes_ask, mid_price)."""
        self.conn.executemany(
            "INSERT INTO price_ticks (ticker, timestamp, yes_bid, yes_ask, mid_price) VALUES (?, ?, ?, ?, ?)",
            ticks,
        )
        self.conn.commit()

    def get_price_series(self, ticker: str, since_minutes: int | None = None) -> list[tuple]:
        """Return (timestamp, mid_price) sorted by time."""
        if since_minutes:
            rows = self.conn.execute(
                """SELECT timestamp, mid_price FROM price_ticks
                   WHERE ticker = ? AND timestamp >= datetime('now', ?)
                   ORDER BY timestamp""",
                (ticker, f"-{since_minutes} minutes"),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT timestamp, mid_price FROM price_ticks WHERE ticker = ? ORDER BY timestamp",
                (ticker,),
            ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def get_tickers_with_data(self) -> list[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT ticker FROM price_ticks"
        ).fetchall()
        return [r[0] for r in rows]

    def get_tick_count(self, ticker: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM price_ticks WHERE ticker = ?", (ticker,)
        ).fetchone()
        return row[0]

    def insert_trade(self, ticker: str, side: str, action: str, price: float,
                     count: int, order_id: str, signal_ticker: str, edge_at_entry: float):
        self.conn.execute(
            """INSERT INTO trades (ticker, side, action, price, count, order_id,
               signal_ticker, edge_at_entry) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (ticker, side, action, price, count, order_id, signal_ticker, edge_at_entry),
        )
        self.conn.commit()

    def get_recent_trades(self, limit: int = 20) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM trades ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def upsert_pair(self, leader: str, follower: str, correlation: float,
                    avg_lag_seconds: float, granger_p: float):
        self.conn.execute(
            """INSERT INTO market_pairs (leader, follower, correlation, avg_lag_seconds, granger_p, updated_at)
               VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(leader, follower) DO UPDATE SET
               correlation=excluded.correlation, avg_lag_seconds=excluded.avg_lag_seconds,
               granger_p=excluded.granger_p, updated_at=CURRENT_TIMESTAMP""",
            (leader, follower, correlation, avg_lag_seconds, granger_p),
        )
        self.conn.commit()

    def get_pairs(self, min_correlation: float = 0.3) -> list[dict]:
        rows = self.conn.execute(
            """SELECT leader, follower, correlation, avg_lag_seconds, granger_p
               FROM market_pairs WHERE ABS(correlation) >= ? ORDER BY ABS(correlation) DESC""",
            (min_correlation,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_all_markets(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM markets").fetchall()
        return [dict(r) for r in rows]
