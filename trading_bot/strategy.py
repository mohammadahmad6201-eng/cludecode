"""The trading rules. Pure math, no network calls, so it is easy to test.

Strategy: follow the DAILY BIAS, always in the market.
  * Bias UP   -> be LONG  (we profit if the price rises)
  * Bias DOWN -> be SHORT (we profit if the price falls)
  * When the bias flips, close the position and take the other side.

How the bias is decided depends on `bias_method` in config.py:
  * "ma"        - daily close above its N-day average = UP, below = DOWN
  * "ema_cross" - fast daily EMA above slow daily EMA = UP, below = DOWN
  * "prev_day"  - yesterday's candle closed green = UP, red = DOWN
"""

from dataclasses import dataclass, field

from .config import Settings


@dataclass
class Signal:
    action: str          # desired position: "LONG", "SHORT" or "FLAT"
    bias: str            # "UP", "DOWN" or "NONE"
    price: float
    reason: str
    indicators: dict = field(default_factory=dict)  # e.g. {"MA 50": 61234.5}


def sma(values: list[float], length: int) -> float:
    return sum(values[-length:]) / length


def ema(values: list[float], length: int) -> float:
    """Exponential moving average (reacts faster to new prices than a simple average)."""
    k = 2 / (length + 1)
    e = sum(values[:length]) / length  # seed with a simple average
    for v in values[length:]:
        e = v * k + e * (1 - k)
    return e


def warmup_candles(s: Settings) -> int:
    """How many candles the rules need before they can decide anything."""
    if s.bias_method == "ma":
        return s.bias_ma + 1
    if s.bias_method == "ema_cross":
        return s.slow_ema * 3  # EMAs need some history to settle
    return 2


def generate_signal(candles, s: Settings) -> Signal:
    """`candles` = finished daily candles, oldest first."""
    need = warmup_candles(s)
    if len(candles) < need:
        raise ValueError(f"Need at least {need} candles, got {len(candles)}")
    closes = [c.close for c in candles]
    price = closes[-1]

    if s.bias_method == "ma":
        avg = sma(closes, s.bias_ma)
        up = price > avg
        diff = (price / avg - 1) * 100
        ind = {f"MA {s.bias_ma}": avg}
        reason = (f"Daily close {'above' if up else 'below'} its {s.bias_ma}-day average "
                  f"({diff:+.1f}%)")
    elif s.bias_method == "ema_cross":
        fast, slow = ema(closes, s.fast_ema), ema(closes, s.slow_ema)
        up = fast > slow
        ind = {f"EMA {s.fast_ema}": fast, f"EMA {s.slow_ema}": slow}
        reason = (f"{s.fast_ema}-day EMA is {'above' if up else 'below'} the "
                  f"{s.slow_ema}-day EMA ({(fast / slow - 1) * 100:+.1f}%)")
    elif s.bias_method == "prev_day":
        last = candles[-1]
        up = last.close > last.open
        ind = {}
        reason = f"Yesterday's candle closed {'green' if up else 'red'} ({(last.close / last.open - 1) * 100:+.1f}%)"
    else:
        raise ValueError(f"Unknown bias_method {s.bias_method!r}")

    if up:
        return Signal("LONG", "UP", price, f"Bias UP: {reason}", ind)
    if s.allow_short:
        return Signal("SHORT", "DOWN", price, f"Bias DOWN: {reason}", ind)
    return Signal("FLAT", "DOWN", price, f"Bias DOWN (shorting off): {reason}", ind)
