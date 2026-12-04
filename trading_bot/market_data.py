"""Downloads price candles from Kraken's free public API (no account needed)."""

import json
import os
import urllib.parse
import urllib.error
import urllib.request
from dataclasses import dataclass

from .config import DATA_DIR

KRAKEN_OHLC_URL = "https://api.kraken.com/0/public/OHLC"


@dataclass
class Candle:
    time: int      # unix timestamp (seconds) when the candle started
    open: float
    high: float
    low: float
    close: float
    volume: float


def fetch_candles(pair: str, candle_minutes: int, include_partial: bool = False) -> list[Candle]:
    """Return up to ~720 of the most recent *finished* candles, oldest first.

    include_partial=True also returns the candle that is still forming (for
    charts only; the bot itself only acts on finished candles)."""
    query = urllib.parse.urlencode({"pair": pair, "interval": candle_minutes})
    with urllib.request.urlopen(f"{KRAKEN_OHLC_URL}?{query}", timeout=20) as resp:
        payload = json.load(resp)

    if payload.get("error"):
        raise RuntimeError(f"Kraken error: {payload['error']}")

    result = payload["result"]
    rows = next(v for k, v in result.items() if k != "last")
    candles = [
        Candle(
            time=int(r[0]),
            open=float(r[1]),
            high=float(r[2]),
            low=float(r[3]),
            close=float(r[4]),
            volume=float(r[6]),
        )
        for r in rows
    ]
    # Kraken's last candle is still in progress; drop it so we only act on
    # completed data.
    return candles if include_partial else candles[:-1]


# ---------------------------------------------------------------------------
# Long history for backtests (Coinbase's free public API, no account needed)
# ---------------------------------------------------------------------------
COINBASE_CANDLES_URL = "https://api.exchange.coinbase.com/products/{product}/candles"
COINBASE_GRANULARITIES = {1: 60, 5: 300, 15: 900, 60: 3600, 360: 21600, 1440: 86400}
KRAKEN_TO_COINBASE = {"XBTUSD": "BTC-USD", "ETHUSD": "ETH-USD", "SOLUSD": "SOL-USD"}
CACHE_DIR = os.path.join(DATA_DIR, "history")


def _coinbase_product(pair: str) -> str:
    if pair in KRAKEN_TO_COINBASE:
        return KRAKEN_TO_COINBASE[pair]
    if pair.endswith("USD"):
        return f"{pair[:-3]}-USD"
    raise ValueError(f"Don't know the Coinbase name for {pair}")


def fetch_history(pair: str, candle_minutes: int, days: int) -> list[Candle]:
    """Download `days` of finished candles (oldest first), cached on disk."""
    import time

    if candle_minutes not in COINBASE_GRANULARITIES:
        # e.g. 240 (4h): download hourly candles and merge them
        base = max(g for g in COINBASE_GRANULARITIES if g < candle_minutes and candle_minutes % g == 0)
        return resample(fetch_history(pair, base, days), candle_minutes)
    gran = COINBASE_GRANULARITIES[candle_minutes]
    product = _coinbase_product(pair)
    end = int(time.time()) // gran * gran  # start of the current (unfinished) candle
    start = end - days * 86400

    cache = f"{CACHE_DIR}/{product}_{candle_minutes}m_{start}_{end}.json"
    if os.path.exists(cache):
        with open(cache) as f:
            return [Candle(**c) for c in json.load(f)]

    by_time: dict[int, Candle] = {}
    chunk = 300 * gran  # Coinbase returns at most 300 candles per request
    t = start
    while t < end:
        t_end = min(t + chunk, end)
        query = urllib.parse.urlencode({
            "granularity": gran,
            "start": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)),
            "end": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t_end)),
        })
        req = urllib.request.Request(
            f"{COINBASE_CANDLES_URL.format(product=product)}?{query}",
            headers={"User-Agent": "paper-trading-bot"},
        )
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    rows = json.load(resp)
                break
            except urllib.error.HTTPError as e:
                if e.code != 429 or attempt == 3:
                    raise
                time.sleep(2 ** attempt)  # rate limited: back off and retry
        # Coinbase rows: [time, low, high, open, close, volume]
        for r in rows:
            ts = int(r[0])
            if start <= ts < end:
                by_time[ts] = Candle(ts, float(r[3]), float(r[2]), float(r[1]), float(r[4]), float(r[5]))
        t = t_end
        time.sleep(0.15)  # stay well under the public rate limit

    candles = [by_time[k] for k in sorted(by_time)]
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(cache, "w") as f:
        json.dump([c.__dict__ for c in candles], f)
    return candles


def resample(candles: list[Candle], minutes: int) -> list[Candle]:
    """Merge small candles into bigger ones, e.g. 60-min -> 240-min (4-hour)."""
    period = minutes * 60
    groups: dict[int, list[Candle]] = {}
    for c in candles:
        groups.setdefault(c.time // period * period, []).append(c)
    step = candles[1].time - candles[0].time if len(candles) > 1 else period
    full = period // step
    out = []
    for t, g in sorted(groups.items()):
        if len(g) < full:
            continue  # skip incomplete groups at the edges
        out.append(Candle(t, g[0].open, max(c.high for c in g), min(c.low for c in g),
                          g[-1].close, sum(c.volume for c in g)))
    return out
