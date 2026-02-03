import logging
from datetime import datetime

import networkx as nx
import numpy as np
from statsmodels.tsa.stattools import grangercausalitytests

from reflex.data.db import Database

log = logging.getLogger(__name__)


def _resample_to_uniform(timestamps: list[str], values: list[float],
                         interval_seconds: float = 5.0) -> np.ndarray:
    """Resample irregular time series to uniform intervals using forward-fill."""
    if len(timestamps) < 2:
        return np.array(values)

    times = [datetime.fromisoformat(t).timestamp() for t in timestamps]
    t_start = times[0]
    t_end = times[-1]
    n_bins = int((t_end - t_start) / interval_seconds) + 1
    if n_bins < 2:
        return np.array(values)

    uniform = np.full(n_bins, np.nan)
    for t, v in zip(times, values):
        idx = int((t - t_start) / interval_seconds)
        idx = min(idx, n_bins - 1)
        uniform[idx] = v

    # Forward-fill NaNs
    last_valid = np.nan
    for i in range(len(uniform)):
        if np.isnan(uniform[i]):
            uniform[i] = last_valid
        else:
            last_valid = uniform[i]

    # Back-fill any leading NaNs
    first_valid = uniform[~np.isnan(uniform)]
    if len(first_valid) > 0:
        uniform[np.isnan(uniform)] = first_valid[0]

    return uniform


def cross_correlation(series_a: np.ndarray, series_b: np.ndarray,
                      max_lag: int = 20) -> tuple[int, float]:
    """Compute cross-correlation at different lags.

    Returns (best_lag, max_correlation).
    Positive lag means series_a leads series_b by that many steps.
    """
    n = min(len(series_a), len(series_b))
    if n < max_lag * 2:
        return 0, 0.0

    # Use changes (returns) rather than levels for stationarity
    da = np.diff(series_a[:n])
    db = np.diff(series_b[:n])

    if np.std(da) == 0 or np.std(db) == 0:
        return 0, 0.0

    best_lag = 0
    best_corr = 0.0

    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            a_slice = da[: len(da) - lag] if lag > 0 else da
            b_slice = db[lag:] if lag > 0 else db
        else:
            a_slice = da[-lag:]
            b_slice = db[: len(db) + lag]

        if len(a_slice) < 10 or len(b_slice) < 10:
            continue

        min_len = min(len(a_slice), len(b_slice))
        corr = np.corrcoef(a_slice[:min_len], b_slice[:min_len])[0, 1]
        if np.isnan(corr):
            continue

        if abs(corr) > abs(best_corr):
            best_corr = corr
            best_lag = lag

    return best_lag, float(best_corr)


def granger_test(series_a: np.ndarray, series_b: np.ndarray,
                 max_lag: int = 5) -> float:
    """Test if series_a Granger-causes series_b.

    Returns minimum p-value across tested lags. Lower = stronger evidence of causality.
    """
    n = min(len(series_a), len(series_b))
    if n < max_lag * 3:
        return 1.0

    # Use changes for stationarity
    da = np.diff(series_a[:n])
    db = np.diff(series_b[:n])

    if np.std(da) == 0 or np.std(db) == 0:
        return 1.0

    data = np.column_stack([db, da])  # [effect, cause]
    try:
        results = grangercausalitytests(data, maxlag=max_lag, verbose=False)
        p_values = [results[lag][0]["ssr_ftest"][1] for lag in range(1, max_lag + 1)]
        return float(min(p_values))
    except Exception as e:
        log.debug(f"Granger test failed: {e}")
        return 1.0


def detect_lead_lag_pairs(db: Database, graph: nx.Graph,
                          min_ticks: int = 100,
                          resample_interval: float = 5.0) -> list[dict]:
    """Analyze all edges in the market graph for lead-lag relationships.

    Returns list of {leader, follower, lag, correlation, granger_p, lag_seconds}.
    """
    pairs = []
    edges = list(graph.edges())
    log.info(f"Analyzing {len(edges)} market pairs for lead-lag relationships...")

    for a, b in edges:
        raw_a = db.get_price_series(a)
        raw_b = db.get_price_series(b)

        if len(raw_a) < min_ticks or len(raw_b) < min_ticks:
            log.debug(f"Skipping {a}-{b}: insufficient data ({len(raw_a)}, {len(raw_b)} ticks)")
            continue

        ts_a, vals_a = zip(*raw_a)
        ts_b, vals_b = zip(*raw_b)

        series_a = _resample_to_uniform(list(ts_a), list(vals_a), resample_interval)
        series_b = _resample_to_uniform(list(ts_b), list(vals_b), resample_interval)

        # Trim to common length
        n = min(len(series_a), len(series_b))
        series_a = series_a[:n]
        series_b = series_b[:n]

        if n < min_ticks:
            continue

        lag, corr = cross_correlation(series_a, series_b)

        if abs(corr) < 0.1:
            continue

        # Determine leader/follower and run Granger test in correct direction
        if lag > 0:
            leader, follower = a, b
            granger_p = granger_test(series_a, series_b)
        elif lag < 0:
            leader, follower = b, a
            granger_p = granger_test(series_b, series_a)
        else:
            # No clear lead-lag at lag=0
            continue

        lag_seconds = abs(lag) * resample_interval
        pairs.append({
            "leader": leader,
            "follower": follower,
            "lag": abs(lag),
            "lag_seconds": lag_seconds,
            "correlation": corr,
            "granger_p": granger_p,
        })

        db.upsert_pair(leader, follower, corr, lag_seconds, granger_p)
        log.info(f"  {leader} -> {follower}: lag={lag_seconds:.0f}s, corr={corr:.3f}, granger_p={granger_p:.4f}")

    pairs.sort(key=lambda p: abs(p["correlation"]), reverse=True)
    return pairs
