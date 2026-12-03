"""Replay the strategy over past candles to see how it WOULD have done.

The AI analyst is not used here (it would cost an API call per signal and
can't be replayed fairly on the past), so this measures the rules alone.
"""

from .config import Settings
from .engine import on_new_candle
from .market_data import Candle
from .paper_broker import PaperBroker
from .strategy import warmup_candles


def run_backtest(candles: list[Candle], s: Settings) -> dict:
    broker = PaperBroker(s, persist=False)
    a = broker.account
    peak, max_drawdown = s.starting_cash, 0.0
    in_long = in_short = 0
    equity_curve = []

    warmup = warmup_candles(s)
    for i in range(warmup, len(candles)):
        c = candles[i]
        on_new_candle(broker, candles[: i + 1], s)
        in_long += a.side == "long"
        in_short += a.side == "short"
        # Worst and best moments inside the candle, for an honest drawdown.
        hi = a.equity(c.high if a.side != "short" else c.low)
        lo = a.equity(c.low if a.side != "short" else c.high)
        peak = max(peak, hi)
        max_drawdown = max(max_drawdown, (peak - lo) / peak)
        equity_curve.append((c.time, a.equity(c.close)))

    final_equity = a.equity(candles[-1].close)
    closed = [t for t in broker.trades if t["side"] in ("SELL", "COVER")]
    wins = [t for t in closed if t["pnl"] > 0]
    n = max(1, len(candles) - warmup)
    longs = [t for t in closed if t["side"] == "SELL"]
    shorts = [t for t in closed if t["side"] == "COVER"]
    return {
        "start_equity": s.starting_cash,
        "final_equity": final_equity,
        "bot_return_pct": (final_equity / s.starting_cash - 1) * 100,
        "buy_and_hold_return_pct": (candles[-1].close / candles[warmup].close - 1) * 100,
        "max_drawdown_pct": max_drawdown * 100,
        "trades": broker.trades,
        "closed_trades": len(closed),
        "win_rate_pct": (len(wins) / len(closed) * 100) if closed else 0.0,
        "long_pnl": sum(t["pnl"] for t in longs),
        "short_pnl": sum(t["pnl"] for t in shorts),
        "total_fees": sum(t["fee"] for t in broker.trades),
        "total_funding": a.total_funding,
        "equity_curve": equity_curve,
        "warmup": warmup,
        "time_long_pct": in_long / n * 100,
        "time_short_pct": in_short / n * 100,
        "time_in_market_pct": (in_long + in_short) / n * 100,
    }


def print_report(r: dict, s: Settings, candles: list[Candle]) -> None:
    days = (candles[-1].time - candles[0].time) / 86400
    print(f"\n=== Backtest: {s.pair}, {s.candle_minutes}-min candles, {days:.0f} days, bias '{s.bias_method}' ===")
    for t in r["trades"]:
        pnl = "" if t["pnl"] is None else f"  P&L ${t['pnl']:+,.2f}"
        print(f"{t['time']}  {t['side']:<5} @ ${t['price']:>10,.2f}{pnl}   ({t['reason']})")
    print("-" * 70)
    print(f"Start:            ${r['start_equity']:,.2f}")
    print(f"End:              ${r['final_equity']:,.2f}")
    print(f"Bot return:       {r['bot_return_pct']:+.2f}%")
    print(f"Buy & hold:       {r['buy_and_hold_return_pct']:+.2f}%   (putting ALL the money in and waiting)")
    print(f"Fair comparison:  {r['buy_and_hold_return_pct'] * s.position_size_pct:+.2f}%   "
          f"(holding {s.position_size_pct:.0%} in coins, the same amount the bot uses per trade)")
    print(f"Worst drop:       {r['max_drawdown_pct']:.2f}%   (max drawdown)")
    print(f"Closed trades:    {r['closed_trades']}   win rate {r['win_rate_pct']:.0f}%")
    print(f"P&L from longs:   ${r['long_pnl']:+,.2f}   from shorts: ${r['short_pnl']:+,.2f}")
    print(f"Fees paid:        ${r['total_fees']:,.2f}   + short borrowing fees ${r['total_funding']:,.2f}")
    print(f"Time long/short:  {r['time_long_pct']:.0f}% / {r['time_short_pct']:.0f}%")
    print("\nPast results don't predict future results. A backtest is a sanity check, not proof.")
