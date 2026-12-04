"""FVG scalping strategy (15-minute candles), filtered by the daily bias.

SHORT setup (daily bias DOWN), on 15-minute candles. Calling the candles
C0, C1, C2, C3 in order:
  C1: a RED candle that leaves a real Fair Value Gap: C0's LOW is above
      C2's HIGH (the gap between them is the FVG).
  C2: a GREEN candle whose HIGH reaches past 50% of C1's full range
      (wick to wick), i.e. it pulls back into the top half of C1.
  C3: CLOSES below C2's high.
  -> Enter SHORT at C3's close.
     Stop-loss: C1's high.
     When price touches C1's low, move the stop to break-even (the entry).
     Take-profit: 1.5 x the risk (entry - 1.5 x (stop - entry)).

LONG setup (daily bias UP) is the mirror image: a GREEN C1 with a bullish
FVG (C0's HIGH below C2's LOW), a RED C2 whose LOW reaches past 50% of C1,
C3 closes above C2's low -> long; stop at C1's low; break-even at C1's high.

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
    breakeven_at: float  # when price touches this, the stop moves to the entry
    fvg_low: float
    fvg_high: float
    time: int          # C3's open time (we enter at its close)
    reason: str


def find_setup(c: list[Candle], i: int, bias: str, s: Settings) -> Setup | None:
    """Check whether candles c[i-3..i] form a setup, with C3 = c[i]."""
    if i < 3 or bias not in ("UP", "DOWN"):
        return None
    c0, c1, c2, c3 = c[i - 3], c[i - 2], c[i - 1], c[i]
    rng = c1.high - c1.low
    if rng <= 0:
        return None
    mid = c1.low + s.scalp_retrace * rng          # 50% of C1, wick to wick

    if bias == "DOWN":
        if not c1.close < c1.open:                 # C1 red
            return None
        if not c0.low > c2.high:                   # real bearish FVG around C1
            return None
        if not c2.close > c2.open:                 # C2 green
            return None
        if not c2.high >= mid:                     # C2 pulls back past 50% of C1
            return None
        if not c3.close < c2.high:                 # C3 closes below C2's high
            return None
        entry, stop, be = c3.close, c1.high, c1.low
        if stop <= entry:
            return None
        target = entry - s.scalp_rr * (stop - entry)
        side, fvg_low, fvg_high = "short", c2.high, c0.low
    else:
        if not c1.close > c1.open:                 # C1 green
            return None
        if not c0.high < c2.low:                   # real bullish FVG around C1
            return None
        if not c2.close < c2.open:                 # C2 red
            return None
        mid_up = c1.high - s.scalp_retrace * rng
        if not c2.low <= mid_up:                   # C2 pulls back past 50% of C1
            return None
        if not c3.close > c2.low:                  # C3 closes above C2's low
            return None
        entry, stop, be = c3.close, c1.low, c1.high
        if stop >= entry:
            return None
        target = entry + s.scalp_rr * (entry - stop)
        side, fvg_low, fvg_high = "long", c0.high, c2.low

    risk_pct = abs(entry - stop) / entry * 100
    reason = (f"{'Bearish' if side == 'short' else 'Bullish'} FVG {fvg_low:,.2f}-{fvg_high:,.2f}, "
              f"C2 retraced past 50% of C1; stop {stop:,.2f} ({risk_pct:.2f}%), "
              f"break-even at {be:,.2f}, target {target:,.2f} ({s.scalp_rr}R)")
    return Setup(side, entry, stop, target, be, fvg_low, fvg_high, c3.time, reason)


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
    cur_day, cur_bias = None, None
    start = next((i for i, c in enumerate(c15) if (c.time // 86400) * 86400 in bias_by_day), len(c15))

    for i in range(max(start, 3), len(c15)):
        c = c15[i]
        if a.side:
            broker.charge_funding(c.close, minutes / 1440)
            broker.check_stops(c.low, c.high, c.open, c.time)
        day = (c.time // 86400) * 86400
        if day != cur_day:
            # carry the last known bias over weekends / market holidays
            cur_day = day
            cur_bias = bias_by_day.get(day, cur_bias)
        if not a.side:
            bias = cur_bias
            st = find_setup(c15, i, bias, s)
            if st:
                setups += 1
                size = position_notional(a.equity(st.entry), st.entry, st.stop, s)
                broker.open(st.side, st.entry, c.time, st.reason, notional=size, stop=st.stop,
                            target=st.target, breakeven_at=st.breakeven_at)
        hi = a.equity(c.high if a.side != "short" else c.low)
        lo = a.equity(c.low if a.side != "short" else c.high)
        peak = max(peak, hi)
        max_dd = max(max_dd, (peak - lo) / peak)
        if i % 96 == 0:
            equity_curve.append((c.time, a.equity(c.close)))

    final = a.equity(c15[-1].close)
    closed = [t for t in broker.trades if t["side"] in ("SELL", "COVER")]
    wins = [t for t in closed if t["pnl"] > 0]
    days = (c15[-1].time - c15[max(start, 3)].time) / 86400 if len(c15) > start + 3 else 0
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
