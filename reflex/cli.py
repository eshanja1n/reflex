import asyncio
import json
import logging
import signal
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from reflex.config import load_config

console = Console()


def _setup_logging(level: str):
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


@click.group()
@click.option("--config", "-c", default="config.yaml", help="Path to config file")
@click.pass_context
def main(ctx, config):
    """Reflex — Kalshi lead-lag trading system."""
    ctx.ensure_object(dict)
    try:
        cfg = load_config(config)
    except FileNotFoundError:
        console.print(f"[red]Config file not found: {config}[/red]")
        console.print("Copy config.example.yaml to config.yaml and fill in your credentials.")
        sys.exit(1)
    ctx.obj["config"] = cfg
    _setup_logging(cfg.log_level)


# ---------------------------------------------------------------------------
# discover
# ---------------------------------------------------------------------------

@main.command()
@click.option("--output", "-o", default="table", type=click.Choice(["table", "json"]))
@click.option("--max-markets", default=None, type=int, help="Override max markets to fetch")
@click.option("--category", "-C", default=None, help="Filter by market category (e.g. sports, politics, economics)")
@click.option("--tag", "-t", default=None, help="Filter by tag within a category (e.g. tennis, football, basketball)")
@click.pass_context
def discover(ctx, output, max_markets, category, tag):
    """Fetch markets, build relationship graph, and show clusters."""
    cfg = ctx.obj["config"]

    from reflex.client.rest import KalshiRest
    from reflex.data.db import Database
    from reflex.discovery.graph import build_market_graph, get_clusters
    from reflex.discovery.grouping import find_similar_titles, group_by_event, group_by_series

    rest = KalshiRest(cfg)
    db = Database(cfg.db_path)

    if category or tag:
        console.print(f"[bold]Fetching series...[/bold]")
        all_series = rest.get_series_list()

        # Filter by category
        if category:
            series_list = [
                s for s in all_series
                if (s.get("category") or "").lower() == category.lower()
            ]
            if not series_list:
                available = sorted({s.get("category", "") for s in all_series if s.get("category")})
                console.print(f"[red]No series found for category '{category}'[/red]")
                console.print(f"Available categories: {', '.join(available)}")
                return
        else:
            series_list = all_series

        # Filter by tag
        if tag:
            tag_lower = tag.lower()
            series_list = [
                s for s in series_list
                if any(t.lower() == tag_lower for t in (s.get("tags") or []))
            ]
            if not series_list:
                # Collect available tags from the category-filtered set
                source = [s for s in all_series if (s.get("category") or "").lower() == category.lower()] if category else all_series
                available_tags = sorted({t for s in source for t in (s.get("tags") or [])})
                label = f" in category '{category}'" if category else ""
                console.print(f"[red]No series found for tag '{tag}'{label}[/red]")
                console.print(f"Available tags: {', '.join(available_tags)}")
                return

        console.print(f"Found {len(series_list)} series")

        markets = []
        for s in series_list:
            s_ticker = s.get("ticker", "")
            if not s_ticker:
                continue
            console.print(f"  Fetching markets for series: {s_ticker}")
            series_markets = rest.get_active_markets(series_ticker=s_ticker)
            markets.extend(series_markets)
        console.print(f"[bold]Fetched {len(markets)} markets across {len(series_list)} series[/bold]")
    else:
        console.print("[bold]Fetching active markets...[/bold]")
        markets = rest.get_active_markets(limit=200)

    if max_markets:
        markets = markets[:max_markets]

    console.print(f"Found {len(markets)} active markets")

    # Normalize market dicts
    normalized = []
    for m in markets:
        d = m if isinstance(m, dict) else m.__dict__
        normalized.append(d)
        db.upsert_market(
            ticker=d.get("ticker", ""),
            event_ticker=d.get("event_ticker", ""),
            title=d.get("title", "") or d.get("yes_sub_title", ""),
            status=d.get("status", ""),
            yes_bid=float(d.get("yes_bid", 0) or 0),
            yes_ask=float(d.get("yes_ask", 0) or 0),
            last_price=float(d.get("last_price", 0) or 0),
            volume_24h=float(d.get("volume_24h", 0) or d.get("volume", 0) or 0),
            open_interest=int(d.get("open_interest", 0) or 0),
            close_time=d.get("close_time"),
        )

    event_groups = group_by_event(normalized)
    series_groups = group_by_series(normalized)
    similar_pairs = find_similar_titles(normalized, threshold=cfg.discovery.similarity_threshold)
    graph = build_market_graph(event_groups, similar_pairs, series_groups)
    clusters = get_clusters(graph)

    if output == "json":
        data = [{"cluster": i, "markets": sorted(c)} for i, c in enumerate(clusters)]
        console.print_json(json.dumps(data, indent=2))
    else:
        table = Table(title=f"Market Clusters ({len(clusters)} groups)")
        table.add_column("Cluster", style="cyan")
        table.add_column("Size", style="green")
        table.add_column("Markets", style="white", max_width=100)
        for i, cluster in enumerate(clusters):
            tickers = sorted(cluster)
            display = ", ".join(tickers[:5])
            if len(tickers) > 5:
                display += f" ... (+{len(tickers) - 5} more)"
            table.add_row(str(i), str(len(cluster)), display)
        console.print(table)

    console.print(f"\n[green]Graph: {graph.number_of_nodes()} markets, {graph.number_of_edges()} edges[/green]")


# ---------------------------------------------------------------------------
# collect
# ---------------------------------------------------------------------------

@main.command()
@click.option("--duration", "-d", default=60, help="Minutes to collect data")
@click.option("--tickers", "-t", multiple=True, help="Specific tickers to monitor (can repeat)")
@click.pass_context
def collect(ctx, duration, tickers):
    """Stream price data via WebSocket into SQLite."""
    cfg = ctx.obj["config"]
    asyncio.run(_collect_async(cfg, duration, list(tickers)))


async def _collect_async(cfg, duration_minutes, tickers):
    from reflex.client.auth import KalshiSigner
    from reflex.client.ws import KalshiWS
    from reflex.data.db import Database
    from reflex.data.ingest import PriceIngestor

    db = Database(cfg.db_path)
    pem_text = cfg.auth.private_key_path.expanduser().read_text()
    signer = KalshiSigner(cfg.auth.api_key_id, pem_text)

    # If no tickers specified, use markets already in DB from discover
    if not tickers:
        console.print("[bold]No tickers specified, loading from database...[/bold]")
        db_markets = db.get_all_markets()
        if db_markets:
            tickers = [m["ticker"] for m in db_markets if m.get("ticker")]
            console.print(f"Found {len(tickers)} markets in database")
        else:
            console.print("[red]No markets in database. Run 'reflex discover' first.[/red]")
            return

    console.print(f"[bold]Collecting data for {len(tickers)} markets for {duration_minutes} minutes[/bold]")

    ingestor = PriceIngestor(db)
    ws = KalshiWS(signer=signer, on_tick=ingestor.handle_tick)

    tick_count = [0]

    def counting_tick(msg):
        tick_count[0] += 1
        if tick_count[0] <= 3:
            console.print(f"  [dim]Sample tick: {msg}[/dim]")
        ingestor.handle_tick(msg)
        if tick_count[0] % 100 == 0:
            console.print(f"  {tick_count[0]} ticks received, {len(ingestor.latest)} markets active")

    ws_counting = KalshiWS(signer=signer, on_tick=counting_tick)

    # Run WS with timeout
    try:
        async def run_with_timeout():
            await ws_counting.connect()
            await ws_counting.subscribe_tickers(tickers)
            await asyncio.wait_for(ws_counting.listen(), timeout=duration_minutes * 60)

        await run_with_timeout()
    except asyncio.TimeoutError:
        console.print(f"\n[green]Collection complete after {duration_minutes} minutes[/green]")
    except KeyboardInterrupt:
        console.print("\n[yellow]Collection interrupted[/yellow]")
    finally:
        ingestor.flush()
        await ws_counting.close()

    console.print(f"Total ticks: {tick_count[0]}")
    console.print(f"Markets with data: {len(ingestor.latest)}")


# ---------------------------------------------------------------------------
# analyze
# ---------------------------------------------------------------------------

@main.command()
@click.option("--min-correlation", default=0.3, help="Minimum correlation threshold")
@click.option("--min-ticks", default=100, help="Minimum data points required")
@click.option("--resample-interval", default=5.0, help="Resampling interval in seconds")
@click.pass_context
def analyze(ctx, min_correlation, min_ticks, resample_interval):
    """Run lead-lag analysis on collected price data."""
    cfg = ctx.obj["config"]

    from reflex.analysis.leadlag import detect_lead_lag_pairs
    from reflex.data.db import Database
    from reflex.discovery.graph import build_market_graph
    from reflex.discovery.grouping import find_similar_titles, group_by_event, group_by_series

    db = Database(cfg.db_path)

    # Rebuild graph from stored markets
    markets = db.get_all_markets()
    if not markets:
        console.print("[red]No markets in database. Run 'discover' first.[/red]")
        return

    console.print(f"[bold]Analyzing {len(markets)} markets...[/bold]")

    event_groups = group_by_event(markets)
    series_groups = group_by_series(markets)
    similar_pairs = find_similar_titles(markets, threshold=cfg.discovery.similarity_threshold)
    graph = build_market_graph(event_groups, similar_pairs, series_groups)

    console.print(f"Graph: {graph.number_of_nodes()} nodes, {graph.number_of_edges()} edges")
    console.print("[bold]Running lead-lag detection...[/bold]")

    pairs = detect_lead_lag_pairs(db, graph, min_ticks=min_ticks, resample_interval=resample_interval)

    if not pairs:
        console.print("[yellow]No lead-lag pairs found. Collect more data or lower thresholds.[/yellow]")
        return

    # Build ticker -> title lookup
    title_map = {m["ticker"]: m.get("title", "") for m in markets}

    table = Table(title=f"Lead-Lag Pairs ({len(pairs)} found)", show_lines=True)
    table.add_column("Leader", style="cyan", no_wrap=True)
    table.add_column("Follower", style="green", no_wrap=True)
    table.add_column("Lag (s)", style="yellow", justify="right")
    table.add_column("Correlation", style="magenta", justify="right")
    table.add_column("Granger p", style="red", justify="right")

    for p in pairs:
        if abs(p["correlation"]) >= min_correlation:
            leader = p["leader"]
            follower = p["follower"]
            leader_label = f"{leader}\n{title_map.get(leader, '')}" if title_map.get(leader) else leader
            follower_label = f"{follower}\n{title_map.get(follower, '')}" if title_map.get(follower) else follower
            table.add_row(
                leader_label,
                follower_label,
                f"{p['lag_seconds']:.0f}",
                f"{p['correlation']:.3f}",
                f"{p['granger_p']:.4f}",
            )

    console.print(table)


# ---------------------------------------------------------------------------
# trade
# ---------------------------------------------------------------------------

@main.command()
@click.option("--dry-run", is_flag=True, help="Paper trade — no real orders")
@click.option("--pairs-file", default=None, help="JSON file with specific leader/follower pairs")
@click.option("--signal-threshold", default=None, type=float, help="Override signal delta threshold")
@click.pass_context
def trade(ctx, dry_run, pairs_file, signal_threshold):
    """Live trading: monitor leaders via WS, execute on followers."""
    cfg = ctx.obj["config"]
    asyncio.run(_trade_async(cfg, dry_run, pairs_file, signal_threshold))


async def _trade_async(cfg, dry_run, pairs_file, signal_threshold):
    from reflex.analysis.signals import SignalDetector
    from reflex.client.auth import KalshiSigner
    from reflex.client.rest import KalshiRest
    from reflex.client.ws import KalshiWS
    from reflex.data.db import Database
    from reflex.data.ingest import PriceIngestor
    from reflex.trading.executor import Executor
    from reflex.trading.risk import RiskManager
    from reflex.trading.strategy import TradingStrategy

    db = Database(cfg.db_path)
    rest = KalshiRest(cfg)

    # Load pairs
    if pairs_file:
        with open(pairs_file) as f:
            pairs = json.load(f)
    else:
        pairs = db.get_pairs(min_correlation=0.3)

    if not pairs:
        console.print("[red]No lead-lag pairs found. Run 'analyze' first or provide --pairs-file.[/red]")
        return

    console.print(f"[bold]Trading with {len(pairs)} pairs (dry_run={dry_run})[/bold]")
    for p in pairs[:10]:
        console.print(f"  {p['leader']} -> {p['follower']} (corr={p['correlation']:.3f})")
    if len(pairs) > 10:
        console.print(f"  ... and {len(pairs) - 10} more")

    # Collect all tickers we need to monitor
    all_tickers = set()
    for p in pairs:
        all_tickers.add(p["leader"])
        all_tickers.add(p["follower"])

    # Setup components
    threshold = signal_threshold or cfg.trading.edge_threshold
    signal_detector = SignalDetector(pairs, threshold_delta=threshold)
    strategy = TradingStrategy(rest, db, cfg.trading)
    risk_mgr = RiskManager(rest, cfg.trading)
    executor = Executor(rest, risk_mgr, db, dry_run=dry_run)
    ingestor = PriceIngestor(db)

    trade_count = [0]

    def on_tick_with_trading(msg):
        """Callback chain: tick -> ingest -> signal -> strategy -> execute."""
        ingestor.handle_tick(msg)

        ticker = msg.get("market_ticker", "")
        if not ticker:
            return

        mid = ingestor.latest.get(ticker)
        if mid is None:
            return

        # Check for signal based on price change
        prev_mid = ingestor.latest.get(ticker)
        # The ingestor already computed the delta in handle_tick,
        # but we need to detect it ourselves here for the signal chain
        # We'll use the ingestor's on_new_tick callback instead

    def on_signal_tick(ticker, mid, delta, timestamp):
        """Called by ingestor when a price changes."""
        signals = signal_detector.on_price_update(ticker, mid, delta, timestamp)
        for sig in signals:
            order = strategy.evaluate_signal(sig)
            if order:
                result = executor.execute(order)
                if result:
                    trade_count[0] += 1
                    console.print(
                        f"[bold green]TRADE #{trade_count[0]}:[/bold green] "
                        f"{order['action']} {order['count']}x {order['side']} {order['ticker']} "
                        f"(edge={order['edge']:+.4f})"
                    )

    ingestor_with_signal = PriceIngestor(db, on_new_tick=on_signal_tick)

    # Setup WS
    pem_text = cfg.auth.private_key_path.expanduser().read_text()
    signer = KalshiSigner(cfg.auth.api_key_id, pem_text)
    ws = KalshiWS(signer=signer, on_tick=ingestor_with_signal.handle_tick)

    console.print(f"[bold]Connecting to WebSocket, monitoring {len(all_tickers)} markets...[/bold]")
    if dry_run:
        console.print("[yellow]DRY RUN mode — no real orders will be placed[/yellow]")
    console.print("Press Ctrl+C to stop.\n")

    try:
        await ws.run(list(all_tickers))
    except KeyboardInterrupt:
        pass
    finally:
        ingestor_with_signal.flush()
        await ws.close()

    console.print(f"\n[bold]Session complete. {trade_count[0]} trades executed.[/bold]")


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------

@main.command()
@click.pass_context
def status(ctx):
    """Show current positions, balance, and recent trades."""
    cfg = ctx.obj["config"]

    from reflex.client.rest import KalshiRest
    from reflex.data.db import Database

    rest = KalshiRest(cfg)
    db = Database(cfg.db_path)

    # Balance
    try:
        balance = rest.get_balance()
        balance_cents = balance.get("balance", 0)
        console.print(f"[bold]Balance:[/bold] ${balance_cents / 100:.2f}")
    except Exception as e:
        console.print(f"[red]Could not fetch balance: {e}[/red]")

    # Positions
    try:
        positions = rest.get_positions()
        if positions:
            pos_table = Table(title="Open Positions")
            pos_table.add_column("Ticker", style="cyan")
            pos_table.add_column("Position", justify="right")
            pos_table.add_column("Avg Price", justify="right")
            for p in positions:
                ticker = p.get("ticker", "")
                pos = p.get("position", 0)
                if pos != 0:
                    pos_table.add_row(
                        ticker,
                        str(pos),
                        f"{p.get('market_exposure', 0)}c",
                    )
            console.print(pos_table)
        else:
            console.print("No open positions.")
    except Exception as e:
        console.print(f"[red]Could not fetch positions: {e}[/red]")

    # Recent trades from local DB
    recent = db.get_recent_trades(limit=10)
    if recent:
        trade_table = Table(title="Recent Trades (local)")
        trade_table.add_column("Time", style="dim")
        trade_table.add_column("Ticker", style="cyan")
        trade_table.add_column("Side")
        trade_table.add_column("Action")
        trade_table.add_column("Count", justify="right")
        trade_table.add_column("Price", justify="right")
        trade_table.add_column("Edge", justify="right")
        trade_table.add_column("Signal From", style="yellow")
        for t in recent:
            trade_table.add_row(
                str(t.get("timestamp", "")),
                t.get("ticker", ""),
                t.get("side", ""),
                t.get("action", ""),
                str(t.get("count", "")),
                f"{t.get('price', 0)}c",
                f"{t.get('edge_at_entry', 0):+.4f}",
                t.get("signal_ticker", ""),
            )
        console.print(trade_table)
    else:
        console.print("No trades recorded yet.")

    # Lead-lag pairs
    pairs = db.get_pairs()
    if pairs:
        console.print(f"\n[bold]{len(pairs)} lead-lag pairs in database[/bold]")


if __name__ == "__main__":
    main()
