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


# ---------------------------------------------------------------------------
# Gold, Nasdaq 100 and other CFDs: Dukascopy's free historical data feed
# ---------------------------------------------------------------------------
DUKASCOPY_URL = "https://datafeed.dukascopy.com/datafeed/{sym}/{y}/{m:02d}/{d:02d}/BID_candles_min_1.bi5"
DUKASCOPY_SYMBOLS = {"XAUUSD": "Gold (XAU/USD)", "USATECHIDXUSD": "Nasdaq 100"}


def _dukascopy_day(sym: str, day_start: int) -> list[Candle]:
    """One UTC day of 1-minute candles (cached on disk). Closed-market minutes are dropped."""
    import lzma
    import struct
    import time

    t = time.gmtime(day_start)
    folder = os.path.join(CACHE_DIR, "dukascopy", sym)
    path = os.path.join(folder, time.strftime("%Y-%m-%d", t) + ".bi5")
    if not os.path.exists(path):
        url = DUKASCOPY_URL.format(sym=sym, y=t.tm_year, m=t.tm_mon - 1, d=t.tm_mday)  # month is 0-based
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        for attempt in range(7):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                break
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    data = b""
                    break
                if attempt == 6:
                    raise
            except OSError:  # connection reset / timeout: the server is asking us to slow down
                if attempt == 6:
                    raise
            time.sleep(min(30, 2 ** attempt))
        os.makedirs(folder, exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    with open(path, "rb") as f:
        data = f.read()
    if not data:
        return []
    raw = lzma.decompress(data)
    out = []
    for k in range(len(raw) // 24):
        sec, o, c, lo, hi, vol = struct.unpack(">5if", raw[k * 24:(k + 1) * 24])
        if vol <= 0:
            continue  # market closed this minute
        out.append(Candle(day_start + sec, o / 1000, hi / 1000, lo / 1000, c / 1000, vol))
    return out


def aggregate(candles: list[Candle], minutes: int) -> list[Candle]:
    """Merge 1-minute candles into bigger ones. Unlike resample(), keeps
    groups with missing minutes (markets that pause trading)."""
    period = minutes * 60
    out: list[Candle] = []
    for c in candles:
        t = c.time // period * period
        if out and out[-1].time == t:
            last = out[-1]
            out[-1] = Candle(t, last.open, max(last.high, c.high), min(last.low, c.low), c.close, last.volume + c.volume)
        else:
            out.append(Candle(t, c.open, c.high, c.low, c.close, c.volume))
    return out


def fetch_dukascopy(sym: str, minutes: int, start: int, end: int) -> list[Candle]:
    """Candles of `minutes` size between two unix times (UTC), oldest first."""
    from concurrent.futures import ThreadPoolExecutor

    days = list(range(start // 86400 * 86400, end, 86400))
    with ThreadPoolExecutor(max_workers=2) as pool:  # be gentle: the free feed throttles
        per_day = list(pool.map(lambda d: _dukascopy_day(sym, d), days))
    ones = [c for day in per_day for c in day if start <= c.time < end]
    return aggregate(ones, minutes)


def fetch_dukascopy_daily(sym: str, year: int) -> list[Candle]:
    """One year of daily candles from Dukascopy (one small file per year, cached)."""
    import lzma
    import struct
    import time
    from datetime import datetime, timezone

    folder = os.path.join(CACHE_DIR, "dukascopy", sym)
    path = os.path.join(folder, f"daily-{year}.bi5")
    if not os.path.exists(path):
        url = f"https://datafeed.dukascopy.com/datafeed/{sym}/{year}/BID_candles_day_1.bi5"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        for attempt in range(7):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                break
            except OSError:
                if attempt == 6:
                    raise
                time.sleep(min(30, 2 ** attempt))
        os.makedirs(folder, exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    with open(path, "rb") as f:
        raw = lzma.decompress(f.read())
    start = int(datetime(year, 1, 1, tzinfo=timezone.utc).timestamp())
    out = []
    for k in range(len(raw) // 24):
        sec, o, c, lo, hi, vol = struct.unpack(">5if", raw[k * 24:(k + 1) * 24])
        if vol > 0:
            out.append(Candle(start + sec, o / 1000, hi / 1000, lo / 1000, c / 1000, vol))
    return out
