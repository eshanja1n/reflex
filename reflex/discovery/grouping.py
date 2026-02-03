import logging
from collections import defaultdict

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

log = logging.getLogger(__name__)


def group_by_event(markets: list[dict]) -> dict[str, list[dict]]:
    """Group markets that share the same event_ticker."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for m in markets:
        et = m.get("event_ticker", "")
        if et:
            groups[et].append(m)
    # Only keep groups with 2+ markets
    return {k: v for k, v in groups.items() if len(v) >= 2}


def group_by_series(markets: list[dict]) -> dict[str, list[dict]]:
    """Group markets by series_ticker or ticker prefix pattern."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for m in markets:
        series = m.get("series_ticker", "")
        if series:
            groups[series].append(m)
        else:
            # Fallback: group by ticker prefix (e.g., "NFL-SUPERBOWL" from "NFL-SUPERBOWL-YES")
            ticker = m.get("ticker", "")
            parts = ticker.rsplit("-", 1)
            if len(parts) == 2:
                groups[parts[0]].append(m)
    return {k: v for k, v in groups.items() if len(v) >= 2}


def find_similar_titles(markets: list[dict], threshold: float = 0.3) -> list[tuple[str, str, float]]:
    """Find market pairs with similar titles using TF-IDF cosine similarity.

    Returns list of (ticker_a, ticker_b, similarity_score).
    """
    if len(markets) < 2:
        return []

    titles = []
    tickers = []
    for m in markets:
        title = m.get("title", "") or m.get("yes_sub_title", "") or m.get("ticker", "")
        titles.append(title)
        tickers.append(m.get("ticker", ""))

    if not any(titles):
        return []

    tfidf = TfidfVectorizer(stop_words="english", min_df=1)
    try:
        matrix = tfidf.fit_transform(titles)
    except ValueError:
        return []

    sim = cosine_similarity(matrix)
    pairs = []
    for i in range(len(tickers)):
        for j in range(i + 1, len(tickers)):
            score = float(sim[i, j])
            if score >= threshold:
                pairs.append((tickers[i], tickers[j], score))

    pairs.sort(key=lambda x: x[2], reverse=True)
    log.info(f"Found {len(pairs)} similar title pairs above threshold {threshold}")
    return pairs
