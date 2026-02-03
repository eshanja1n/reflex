# Reflex

Reflex is a lead-lag trading system for [Kalshi](https://kalshi.com) prediction markets. It finds pairs of related markets where one tends to move before the other, then trades on the follower when the leader moves.

The idea is simple: prediction markets on related outcomes (e.g., "Will total points be over 220?" and "Will total points be over 225?" in the same game) don't always update at the same time. Reflex looks for these delays and tries to trade on them.

## How it works

Reflex runs as a pipeline with four steps:

1. **Discover** — Pull markets from Kalshi and group related ones together using shared events, series, and title similarity (TF-IDF). This builds a graph of which markets are likely to be connected.

2. **Collect** — Stream real-time price data over WebSocket and store it locally in SQLite. The more data you collect (especially during active trading hours), the better the analysis.

3. **Analyze** — Run cross-correlation and Granger causality tests on the collected price data to find pairs where one market consistently moves before another.

4. **Trade** — Monitor leader markets in real-time and place orders on follower markets when a signal fires. Supports dry-run mode for paper trading.

## Setup

Requires Python 3.11+.

```bash
# Clone and install
git clone <repo-url>
cd reflex
pip install -e .

# Configure
cp config.example.yaml config.yaml
```

Edit `config.yaml` with your Kalshi API key and private key path:

```yaml
auth:
  api_key_id: "your-api-key-id"
  private_key_path: "path/to/private_key.pem"
```

You can get API credentials from your [Kalshi account settings](https://kalshi.com/account/settings).

## Usage

```bash
# Find related tennis markets
reflex discover --category sports --tag tennis

# Collect price data for 60 minutes
reflex collect -d 60

# Run lead-lag analysis
reflex analyze

# Paper trade based on detected pairs
reflex trade --dry-run

# Check account status and recent trades
reflex status
```

### Filtering markets

Kalshi has over a million active markets, so you'll want to narrow your search. The `discover` command supports filtering by category and tag:

```bash
# Browse a whole category
reflex discover --category politics

# Narrow to a specific tag within a category
reflex discover --category sports --tag basketball

# Cap the number of markets
reflex discover --category sports --tag tennis --max-markets 500
```

If you pass an invalid category or tag, Reflex will print the available options.

### Tuning analysis

The `analyze` command has a few knobs:

```bash
reflex analyze --min-ticks 20 --min-correlation 0.2 --resample-interval 5
```

- `--min-ticks` — Minimum number of price updates a market needs before it's included (default: 100). Lower this if you have less data.
- `--min-correlation` — Minimum correlation to show in results (default: 0.3).
- `--resample-interval` — How often to sample prices in seconds (default: 5).

### Reading the results

The analyze output shows a table of lead-lag pairs:

| Column | What it means |
|--------|---------------|
| Leader | The market that moves first |
| Follower | The market that moves second |
| Lag (s) | How many seconds the follower trails behind |
| Correlation | Strength of the relationship (-1 to 1, higher magnitude = stronger) |
| Granger p | Statistical significance (lower = more confident; aim for < 0.05) |

## Configuration

Full `config.yaml` options:

```yaml
auth:
  api_key_id: "your-api-key-id"
  private_key_path: "~/.kalshi/private_key.pem"

trading:
  edge_threshold: 0.05          # Minimum edge to trigger a trade
  max_position_contracts: 50    # Max contracts per market
  max_total_exposure_cents: 5000 # Portfolio-level exposure cap
  cooldown_seconds: 30          # Min seconds between trades on same market
  min_liquidity_contracts: 5    # Min orderbook depth to trade
  order_type: "limit"           # Order type (limit or market)

discovery:
  similarity_threshold: 0.3     # Title similarity cutoff for grouping
  max_markets: 500

db_path: "reflex.db"
log_level: "INFO"
```

## Project structure

```
reflex/
  cli.py              # CLI entry point (click)
  config.py           # Config loading and validation
  client/
    auth.py           # Kalshi RSA authentication
    rest.py           # REST API client with rate limiting
    ws.py             # WebSocket client for real-time data
  data/
    models.py         # Data classes (Market, PriceTick, etc.)
    db.py             # SQLite database
    ingest.py         # Real-time tick ingestion
  discovery/
    grouping.py       # Market grouping (event, series, title similarity)
    graph.py          # Relationship graph (NetworkX)
  analysis/
    leadlag.py        # Cross-correlation and Granger causality
    signals.py        # Real-time signal generation
  trading/
    strategy.py       # Trade evaluation
    executor.py       # Order execution
    risk.py           # Risk management
```

## Tips

- Collect data during active trading hours when markets are moving. Quiet markets won't produce useful lead-lag signals.
- More data is better. 10 minutes might find a pair or two; an hour will find more reliable ones.
- Start with `--dry-run` before trading with real money.
- The Granger p-value matters. A pair with high correlation but p > 0.05 might just be coincidence.
