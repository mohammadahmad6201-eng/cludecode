"""Command-line entry point.

    python -m trading_bot backtest     # test the rules on the last year (--days to change)
    python -m trading_bot check        # look at the market once, maybe paper-trade
    python -m trading_bot run          # keep paper trading until you press Ctrl+C
    python -m trading_bot status       # show the paper account
    python -m trading_bot reset        # wipe the paper account and start over
"""

import argparse
import os

from .backtest import print_report, run_backtest
from .bot import LAST_CANDLE_FILE, run_forever, step
from .config import SETTINGS
from .market_data import fetch_candles, fetch_history
from .paper_broker import PaperBroker


def main() -> None:
    p = argparse.ArgumentParser(prog="trading_bot", description="Crypto paper-trading bot")
    p.add_argument("command", choices=["backtest", "check", "run", "status", "reset"])
    p.add_argument("--pair", help="e.g. XBTUSD, ETHUSD")
    p.add_argument("--candles", type=int, help="candle size in minutes, e.g. 15, 60, 240")
    p.add_argument("--no-ai", action="store_true", help="trade on rules only")
    p.add_argument("--days", type=int, default=365, help="backtest length in days (default 365)")
    args = p.parse_args()

    s = SETTINGS
    if args.pair:
        s.pair = args.pair.upper()
    if args.candles:
        s.candle_minutes = args.candles
    if args.no_ai:
        s.use_ai = False

    if args.command == "backtest":
        candles = fetch_history(s.pair, s.candle_minutes, args.days)
        print_report(run_backtest(candles, s), s, candles)
    elif args.command == "check":
        step(s, PaperBroker(s))
    elif args.command == "run":
        run_forever(s)
    elif args.command == "status":
        a = PaperBroker(s).account
        price = fetch_candles(s.pair, s.candle_minutes)[-1].close
        print(f"Cash ${a.cash:,.2f} | coins {a.coins:.6f} | {s.pair} ${price:,.2f} | "
              f"equity ${a.equity(price):,.2f} (started with ${s.starting_cash:,.2f})")
    elif args.command == "reset":
        for f in (s.state_file, s.trade_log_file, LAST_CANDLE_FILE):
            if os.path.exists(f):
                os.remove(f)
        print(f"Paper account reset to ${s.starting_cash:,.2f}.")


if __name__ == "__main__":
    main()
