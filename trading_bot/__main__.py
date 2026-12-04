"""Command-line entry point.

    python -m trading_bot backtest     # test the rules on the last year (--days to change)
    python -m trading_bot check        # look at the market once, maybe paper-trade
    python -m trading_bot run          # keep paper trading until you press Ctrl+C
    python -m trading_bot status       # show the paper account
    python -m trading_bot reset        # wipe the paper account and start over
    python -m trading_bot dashboard    # open the trading dashboard in your browser
    python -m trading_bot report       # write STATUS.md (the cloud bot's status page)
    python -m trading_bot backtest-scalp  # test the 15-minute FVG scalping setup
"""

import argparse
import os

from .backtest import print_report, run_backtest
from .bot import ACTIVITY_FILE, EQUITY_FILE, LAST_CANDLE_FILE, run_forever, step
from .config import SETTINGS
from .market_data import fetch_candles, fetch_history
from .paper_broker import PaperBroker
from .strategy import warmup_candles


def main() -> None:
    p = argparse.ArgumentParser(prog="trading_bot", description="Crypto paper-trading bot")
    p.add_argument("command", choices=["backtest", "check", "run", "status", "reset", "dashboard", "report", "backtest-scalp"])
    p.add_argument("--pair", help="e.g. XBTUSD, ETHUSD")
    p.add_argument("--candles", type=int, help="candle size in minutes, e.g. 15, 60, 240")
    p.add_argument("--no-ai", action="store_true", help="trade on rules only")
    p.add_argument("--days", type=int, default=365, help="backtest length in days (default 365)")
    p.add_argument("--port", type=int, default=8050, help="dashboard port (default 8050)")
    p.add_argument("--no-browser", action="store_true", help="don't open the browser automatically")
    args = p.parse_args()

    s = SETTINGS
    if args.pair:
        s.pair = args.pair.upper()
    if args.candles:
        s.candle_minutes = args.candles
    if args.no_ai:
        s.use_ai = False

    if args.command == "backtest":
        extra = warmup_candles(s) * s.candle_minutes // 1440 + 1  # history the averages need
        candles = fetch_history(s.pair, s.candle_minutes, args.days + extra)
        print_report(run_backtest(candles, s), s, candles)
    elif args.command == "check":
        step(s, PaperBroker(s))
    elif args.command == "run":
        run_forever(s)
    elif args.command == "status":
        a = PaperBroker(s).account
        price = fetch_candles(s.pair, s.candle_minutes, include_partial=True)[-1].close
        pos = f"{a.side.upper()} {a.coins:.6f} from ${a.entry_price:,.2f}" if a.side else "no position"
        print(f"{s.pair} ${price:,.2f} | {pos} | cash ${a.cash:,.2f} | "
              f"equity ${a.equity(price):,.2f} (started with ${s.starting_cash:,.2f})")
    elif args.command == "backtest-scalp":
        from .scalp import run_scalp_backtest
        c15 = fetch_history(s.pair, s.scalp_candle_minutes, args.days)
        daily = fetch_history(s.pair, 1440, args.days + s.bias_ma + 5)
        r = run_scalp_backtest(c15, daily, s)
        print(f"\n=== FVG scalp backtest: {s.pair}, {s.scalp_candle_minutes}-min candles, {args.days} days, "
              f"fee {s.fee_pct:.2%} per side ===")
        for t in r["trades"][-20:]:
            pnl = "" if t["pnl"] is None else f"  P&L ${t['pnl']:+,.2f}"
            print(f"{t['time']}  {t['side']:<5} @ ${t['price']:>10,.2f}{pnl}   ({t['reason']})")
        print("-" * 70)
        print(f"Return:          {r['bot_return_pct']:+.2f}%   (before fees: {r['pnl_before_fees'] / s.starting_cash * 100:+.2f}%)")
        print(f"Trades:          {r['closed_trades']} ({r['trades_per_week']:.1f} per week), win rate {r['win_rate_pct']:.0f}%")
        print(f"Worst drop:      {r['max_drawdown_pct']:.2f}%")
        print(f"Fees paid:       ${r['total_fees']:,.2f}")
    elif args.command == "report":
        from .report import STATUS_FILE, write_report
        write_report(s, ACTIVITY_FILE, EQUITY_FILE)
        print(f"Wrote {STATUS_FILE}")
    elif args.command == "dashboard":
        from .dashboard.server import serve
        serve(args.port, open_browser=not args.no_browser, s=s)
    elif args.command == "reset":
        for f in (s.state_file, s.trade_log_file, LAST_CANDLE_FILE, ACTIVITY_FILE, EQUITY_FILE):
            if os.path.exists(f):
                os.remove(f)
        print(f"Paper account reset to ${s.starting_cash:,.2f}.")


if __name__ == "__main__":
    main()
