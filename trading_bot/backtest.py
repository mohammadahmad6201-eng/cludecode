"""Replay the strategy over past candles to see how it WOULD have done.

The AI analyst is not used here (it would cost an API call per signal and
can't be replayed fairly on the past), so this measures the rules alone.
"""

from .config import Settings
from .market_data import Candle
from .paper_broker import PaperBroker
from .strategy import generate_signal


def run_backtest(candles: list[Candle], s: Settings) -> dict:
    broker = PaperBroker(s, persist=False)
    closes = [c.close for c in candles]
    peak, max_drawdown = s.starting_cash, 0.0

    for i in range(s.slow_ma + 1, len(candles)):
        c = candles[i]
        broker.check_stops(c.close, c.time)
        sig = generate_signal(closes[: i + 1], s)
        if sig.action == "BUY":
            broker.buy(c.close, c.time, sig.reason)
        elif sig.action == "SELL":
            broker.sell(c.close, c.time, sig.reason)

        equity = broker.account.equity(c.close)
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, (peak - equity) / peak)

    final_price = candles[-1].close
    final_equity = broker.account.equity(final_price)
    closed = [t for t in broker.trades if t["side"] == "SELL"]
    wins = [t for t in closed if t["pnl"] > 0]
    first_price = candles[s.slow_ma + 1].close

    return {
        "start_equity": s.starting_cash,
        "final_equity": final_equity,
        "bot_return_pct": (final_equity / s.starting_cash - 1) * 100,
        "buy_and_hold_return_pct": (final_price / first_price - 1) * 100,
        "max_drawdown_pct": max_drawdown * 100,
        "trades": broker.trades,
        "closed_trades": len(closed),
        "win_rate_pct": (len(wins) / len(closed) * 100) if closed else 0.0,
    }


def print_report(r: dict, s: Settings, candles: list[Candle]) -> None:
    days = (candles[-1].time - candles[0].time) / 86400
    print(f"\n=== Backtest: {s.pair}, {s.candle_minutes}-min candles, last {days:.0f} days ===")
    for t in r["trades"]:
        pnl = "" if t["pnl"] is None else f"  P&L ${t['pnl']:+,.2f}"
        print(f"{t['time']}  {t['side']:<4} @ ${t['price']:>10,.2f}{pnl}   ({t['reason']})")
    print("-" * 70)
    print(f"Start:            ${r['start_equity']:,.2f}")
    print(f"End:              ${r['final_equity']:,.2f}")
    print(f"Bot return:       {r['bot_return_pct']:+.2f}%")
    print(f"Buy & hold:       {r['buy_and_hold_return_pct']:+.2f}%   (just buying and waiting)")
    print(f"Worst drop:       {r['max_drawdown_pct']:.2f}%   (max drawdown)")
    print(f"Closed trades:    {r['closed_trades']}   win rate {r['win_rate_pct']:.0f}%")
    print("\nPast results don't predict future results. A short test like this is a sanity check, not proof.")
