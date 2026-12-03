"""The trading rules. Pure math, no network calls, so it is easy to test.

Strategy: moving-average crossover with an RSI filter.
  * BUY  when the fast average crosses ABOVE the slow average
         (an uptrend may be starting) and RSI is not overbought.
  * SELL when the fast average crosses BELOW the slow average
         (the uptrend may be over) and RSI is not already oversold.
  * Optional trend filter: only BUY when the price is above its long-term
    average, so the bot doesn't keep buying in a falling market.
  * Otherwise HOLD.
"""

from dataclasses import dataclass

from .config import Settings


@dataclass
class Signal:
    action: str        # "BUY", "SELL" or "HOLD"
    price: float
    reason: str
    fast_ma: float
    slow_ma: float
    rsi: float


def sma(values: list[float], length: int) -> float:
    return sum(values[-length:]) / length


def rsi(closes: list[float], period: int) -> float:
    """Relative Strength Index (0-100). Above 70 = 'overbought', below 30 = 'oversold'."""
    gains, losses = 0.0, 0.0
    for prev, cur in zip(closes[-period - 1:-1], closes[-period:]):
        change = cur - prev
        if change > 0:
            gains += change
        else:
            losses -= change
    if losses == 0:
        return 100.0
    rs = (gains / period) / (losses / period)
    return 100 - 100 / (1 + rs)


def generate_signal(closes: list[float], s: Settings) -> Signal:
    needed = max(s.slow_ma, s.trend_ma) + 1
    if len(closes) < needed:
        raise ValueError(f"Need at least {needed} candles, got {len(closes)}")

    fast_now, slow_now = sma(closes, s.fast_ma), sma(closes, s.slow_ma)
    fast_prev, slow_prev = sma(closes[:-1], s.fast_ma), sma(closes[:-1], s.slow_ma)
    r = rsi(closes, s.rsi_period)
    price = closes[-1]

    def sig(action: str, reason: str) -> Signal:
        return Signal(action, price, reason, fast_now, slow_now, r)

    crossed_up = fast_prev <= slow_prev and fast_now > slow_now
    crossed_down = fast_prev >= slow_prev and fast_now < slow_now

    if crossed_up:
        if r >= s.rsi_overbought:
            return sig("HOLD", f"Bullish crossover but RSI {r:.0f} is overbought")
        if s.trend_ma and price < sma(closes, s.trend_ma):
            return sig("HOLD", f"Bullish crossover but price is below its {s.trend_ma}-candle average (downtrend)")
        return sig("BUY", f"Fast MA crossed above slow MA (RSI {r:.0f})")
    if crossed_down:
        if r <= s.rsi_oversold:
            return sig("HOLD", f"Bearish crossover but RSI {r:.0f} is oversold")
        return sig("SELL", f"Fast MA crossed below slow MA (RSI {r:.0f})")
    return sig("HOLD", "No crossover")
