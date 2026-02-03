import logging

import networkx as nx

log = logging.getLogger(__name__)


def build_market_graph(
    event_groups: dict[str, list[dict]],
    similar_pairs: list[tuple[str, str, float]],
    series_groups: dict[str, list[dict]],
) -> nx.Graph:
    """Build a graph where nodes are markets and edges represent economic relationships.

    Edge types: "event" (same event), "similarity" (title match), "series" (same series).
    """
    G = nx.Graph()

    # Add edges for markets in the same event
    for event_ticker, markets in event_groups.items():
        tickers = [m.get("ticker", "") for m in markets]
        for t in tickers:
            if not G.has_node(t):
                G.add_node(t, event=event_ticker)
        for i, a in enumerate(tickers):
            for b in tickers[i + 1 :]:
                if a and b:
                    G.add_edge(a, b, rel="event", event=event_ticker)

    # Add edges for similar titles
    for a, b, score in similar_pairs:
        if a and b:
            if G.has_edge(a, b):
                G[a][b]["similarity"] = score
            else:
                G.add_edge(a, b, rel="similarity", score=score)

    # Add edges for same series
    for prefix, markets in series_groups.items():
        tickers = [m.get("ticker", "") for m in markets]
        for i, a in enumerate(tickers):
            for b in tickers[i + 1 :]:
                if a and b:
                    if G.has_edge(a, b):
                        G[a][b]["series"] = prefix
                    else:
                        G.add_edge(a, b, rel="series", prefix=prefix)

    log.info(f"Market graph: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")
    return G


def get_clusters(G: nx.Graph) -> list[set[str]]:
    """Return connected components as market clusters, sorted by size descending."""
    components = list(nx.connected_components(G))
    components.sort(key=len, reverse=True)
    return components


def get_neighbors(G: nx.Graph, ticker: str) -> list[str]:
    if ticker in G:
        return list(G.neighbors(ticker))
    return []


def get_edge_pairs(G: nx.Graph) -> list[tuple[str, str, dict]]:
    """Return all edges with their attributes."""
    return list(G.edges(data=True))
