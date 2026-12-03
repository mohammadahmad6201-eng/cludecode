"""Downloads price candles from Kraken's free public API (no account needed)."""

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass

KRAKEN_OHLC_URL = "https://api.kraken.com/0/public/OHLC"


@dataclass
class Candle:
    time: int      # unix timestamp (seconds) when the candle started
    open: float
    high: float
    low: float
    close: float
    volume: float


def fetch_candles(pair: str, candle_minutes: int) -> list[Candle]:
    """Return up to ~720 of the most recent *finished* candles, oldest first."""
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
    return candles[:-1]
