"""FVG scalping strategy (15-minute candles), filtered by the daily bias.

SHORT setup (daily bias DOWN), five 15-minute candles in a row:
  1-3. A bearish Fair Value Gap (FVG): candle 1's LOW is above candle 3's HIGH.
       The gap between them is the FVG.
  4.   G: the next candle is GREEN (a pullback up).
  5.   N: the next candle goes ABOVE G's high by more than 50% of G's size
       (G's high - G's low), then CLOSES back inside G's range.
  -> Enter SHORT at N's close.
     Stop-loss: just above the FVG (the top of the gap).
     Take-profit: 1.5 x the risk (entry - 1.5 x (stop - entry)).

LONG setup (daily bias UP) is the mirror image: bullish FVG (candle 1's HIGH
below candle 3's LOW), a RED candle G, then N goes BELOW G's low by more than
50% of G's size and closes back inside G's range. Stop just below the FVG.

Position size: risk a fixed share of the account (1% by default), so a
stop-loss loses that much; never more than the account itself (no leverage).
"""

from dataclasses import dataclass

from .config import Settings
from .market_data import Candle


@dataclass
class Setup:
    side: str          # "long" or "short"
    entry: float
    stop: float
    target: float
    fvg_low: float
    fvg_high: float
    time: int          # N's open time (we enter at its close)
    reason: str


def find_setup(c: list[Candle], i: int, bias: str, s: Settings) -> Setup | None:
    """Check whether candles c[i-4..i] form a setup, with N = c[i]."""
    if i < 4 or bias not in ("UP", "DOWN"):
        return None
    c1, c3, g, n = c[i - 4], c[i - 2], c[i - 1], c[i]
    g_size = g.high - g.low
    if g_size <= 0:
        return None
    over = s.scalp_overshoot * g_size

    if bias == "DOWN":
        if not c1.low > c3.high:            # bearish FVG
            return None
        if not g.close > g.open:            # G is green
            return None
        if not n.high > g.high + over:      # N pokes 50%+ above G
            return None
        if not g.low <= n.close <= g.high:  # ...and closes back inside G
            return None
        fvg_low, fvg_high = c3.high, c1.low
        stop_base = c1.high if s.scalp_stop_mode == "candle1" else fvg_high
        stop = stop_base * (1 + s.scalp_stop_buffer_pct)
        entry = n.close
        if stop <= entry:
            return None  # price already above the FVG: no valid stop
        target = entry - s.scalp_rr * (stop - entry)
        side = "short"
    else:
        if not c1.high < c3.low:            # bullish FVG
            return None
        if not g.close < g.open:            # G is red
            return None
        if not n.low < g.low - over:        # N pokes 50%+ below G
            return None
        if not g.low <= n.close <= g.high:
            return None
        fvg_low, fvg_high = c1.high, c3.low
        stop_base = c1.low if s.scalp_stop_mode == "candle1" else fvg_low
        stop = stop_base * (1 - s.scalp_stop_buffer_pct)
        entry = n.close
        if stop >= entry:
            return None
        target = entry + s.scalp_rr * (entry - stop)
        side = "long"

    risk_pct = abs(entry - stop) / entry * 100
    reason = (f"{'Bearish' if side == 'short' else 'Bullish'} FVG {fvg_low:,.2f}-{fvg_high:,.2f}, "
              f"pullback rejected; stop {stop:,.2f} ({risk_pct:.2f}% away), "
              f"target {target:,.2f} ({s.scalp_rr}R)")
    return Setup(side, entry, stop, target, fvg_low, fvg_high, n.time, reason)


def position_notional(equity: float, entry: float, stop: float, s: Settings) -> float:
    """Dollar size so that hitting the stop loses `scalp_risk_pct` of the account."""
    stop_dist = abs(entry - stop) / entry
    if stop_dist <= 0:
        return 0.0
    return min(equity * s.scalp_risk_pct / stop_dist, equity * s.scalp_max_notional_pct)


def daily_bias_by_day(daily: list[Candle], s: Settings) -> dict[int, str]:
    """For each UTC day, the bias known at the START of that day
    (from finished daily candles only, so no peeking into the future)."""
    out = {}
    closes = [d.close for d in daily]
    for k in range(s.bias_ma - 1, len(daily)):
        avg = sum(closes[k - s.bias_ma + 1:k + 1]) / s.bias_ma
        out[daily[k].time + 86400] = "UP" if closes[k] > avg else "DOWN"
    return out


def run_scalp_backtest(c15: list[Candle], daily: list[Candle], s: Settings) -> dict:
    """Replay the scalping rules over 15-minute candles. Uses the same paper
    broker as the live bot: taker fee on entry and exit, short borrowing fee,
    stops checked against each candle's high/low (stop first if both hit)."""
    from .paper_broker import PaperBroker

    broker = PaperBroker(s, persist=False)
    a = broker.account
    bias_by_day = daily_bias_by_day(daily, s)
    minutes = s.scalp_candle_minutes
    peak, max_dd = s.starting_cash, 0.0
    equity_curve, setups, skipped_no_bias = [], 0, 0
    start = next((i for i, c in enumerate(c15) if (c.time // 86400) * 86400 in bias_by_day), len(c15))

    for i in range(max(start, 4), len(c15)):
        c = c15[i]
        if a.side:
            broker.charge_funding(c.close, minutes / 1440)
            broker.check_stops(c.low, c.high, c.open, c.time)
        if not a.side:
            bias = bias_by_day.get((c.time // 86400) * 86400)
            st = find_setup(c15, i, bias, s)
            if st:
                setups += 1
                size = position_notional(a.equity(st.entry), st.entry, st.stop, s)
                broker.open(st.side, st.entry, c.time, st.reason, notional=size, stop=st.stop, target=st.target)
        hi = a.equity(c.high if a.side != "short" else c.low)
        lo = a.equity(c.low if a.side != "short" else c.high)
        peak = max(peak, hi)
        max_dd = max(max_dd, (peak - lo) / peak)
        if i % 96 == 0:
            equity_curve.append((c.time, a.equity(c.close)))

    final = a.equity(c15[-1].close)
    closed = [t for t in broker.trades if t["side"] in ("SELL", "COVER")]
    wins = [t for t in closed if t["pnl"] > 0]
    days = (c15[-1].time - c15[max(start, 4)].time) / 86400 if len(c15) > start + 4 else 0
    return {
        "start_equity": s.starting_cash,
        "final_equity": final,
        "bot_return_pct": (final / s.starting_cash - 1) * 100,
        "max_drawdown_pct": max_dd * 100,
        "trades": broker.trades,
        "closed_trades": len(closed),
        "trades_per_week": len(closed) / max(days / 7, 1e-9),
        "win_rate_pct": len(wins) / len(closed) * 100 if closed else 0.0,
        "long_pnl": sum(t["pnl"] for t in closed if t["side"] == "SELL"),
        "short_pnl": sum(t["pnl"] for t in closed if t["side"] == "COVER"),
        "total_fees": sum(t["fee"] for t in broker.trades),
        "total_funding": a.total_funding,
        "pnl_before_fees": sum(t["pnl"] for t in closed) + sum(t["fee"] for t in broker.trades) + a.total_funding,
        "equity_curve": equity_curve,
    }
