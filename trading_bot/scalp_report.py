"""The `backtest-scalp` command: test the FVG scalping setup on Bitcoin,
gold or the Nasdaq 100, at several trading-cost levels.

    python -m trading_bot backtest-scalp --market gold --year 2025 --cash 500
"""

import time
from collections import OrderedDict
from dataclasses import replace
from datetime import datetime, timezone

from .config import Settings
from .market_data import fetch_dukascopy, fetch_dukascopy_daily, fetch_history
from .scalp import run_scalp_backtest

MARKETS = {
    # name: (data symbol, label, cost levels per side to compare)
    "btc": ("XBTUSD", "Bitcoin", [(0.0026, "Kraken spot 0.26%"), (0.0010, "low-fee spot 0.10%"),
                                  (0.0005, "futures 0.05%")]),
    # Gold: PAXG on Coinbase (a token backed 1:1 by gold, so it tracks the gold
    # price); history starts May 2025. Costs are modelled as a gold broker's.
    "gold": ("PAXGUSD", "Gold (via PAXG)", [(0.0002, "retail CFD ~0.02%"), (0.0001, "good broker ~0.01%"),
                                          (0.00005, "futures ~0.005%")]),
    "nasdaq": ("USATECHIDXUSD", "Nasdaq 100", [(0.0002, "retail CFD ~0.02%"), (0.0001, "good broker ~0.01%"),
                                               (0.00005, "futures ~0.005%")]),
}


def _utc(y, m=1, d=1):
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())


def load(market: str, year: int | None, days: int, s: Settings):
    sym, label, _ = MARKETS[market]
    if market in ("btc", "gold"):
        if market == "gold" and not year and days > 600:
            days = 600  # PAXG history on Coinbase starts in May 2025
        if year:
            days = (int(time.time()) - _utc(year)) // 86400 + 1
        c15 = fetch_history(sym, s.scalp_candle_minutes, days)
        daily = fetch_history(sym, 1440, days + s.bias_ma + 10)
        if year:
            c15 = [c for c in c15 if _utc(year) <= c.time < _utc(year + 1)]
        return label, c15, daily
    year = year or datetime.now(timezone.utc).year - 1
    print(f"Downloading {label} for {year} from Dukascopy (first run: a few minutes; saved for next time)...",
          flush=True)
    daily = fetch_dukascopy_daily(sym, year - 1) + fetch_dukascopy_daily(sym, year)
    c15 = []
    for m in range(1, 13):  # month by month, so you can see progress
        a, b = _utc(year, m), _utc(year + (m == 12), m % 12 + 1)
        c15 += fetch_dukascopy(sym, s.scalp_candle_minutes, a, b)
        print(f"  {datetime(year, m, 1):%b} done", flush=True)
    return label, c15, daily


def _months(curve, final):
    m = OrderedDict()
    for t, v in curve:
        m.setdefault(datetime.fromtimestamp(t, timezone.utc).strftime("%b %y"), v)
    return " | ".join(f"{k} ${v:,.0f}" for k, v in m.items()) + f" | end ${final:,.0f}"


def run_scalp_cli(s: Settings, market: str, year: int | None, days: int) -> None:
    label, c15, daily = load(market, year, days, s)
    if not c15:
        print("No price data found for that period.")
        return
    first = datetime.fromtimestamp(c15[0].time, timezone.utc)
    last = datetime.fromtimestamp(c15[-1].time, timezone.utc)
    start = s.starting_cash
    print(f"\n=== FVG scalp on {label}: {first:%Y-%m-%d} to {last:%Y-%m-%d}, ${start:,.0f} to start ===")
    print(f"Price: {c15[0].open:,.2f} -> {c15[-1].close:,.2f} "
          f"(buy & hold {(c15[-1].close / c15[0].open - 1) * 100:+.1f}%)\n")

    sizing = [(1.0, "no leverage"), (20.0, "true 1% risk (leverage up to 20x)")]
    detail = None
    for fee, fee_label in MARKETS[market][2] + [(0.0, "NO costs at all")]:
        for lev, lev_label in sizing:
            r = run_scalp_backtest(c15, daily, replace(s, fee_pct=fee, scalp_max_notional_pct=lev, use_ai=False))
            print(f"{fee_label:<20} {lev_label:<34} ${start:,.0f} -> ${r['final_equity']:>10,.2f} "
                  f"({r['bot_return_pct']:+7.1f}%) | {r['closed_trades']} trades, won {r['win_rate_pct']:3.0f}% | "
                  f"costs ${r['total_fees']:,.0f} | worst drop {r['max_drawdown_pct']:.0f}%")
            if detail is None:
                detail = (fee_label, lev_label, r)
    fee_label, lev_label, r = detail
    print(f"\nMonth by month ({fee_label}, {lev_label}):\n  " + _months(r["equity_curve"], r["final_equity"]))
    closed = [t for t in r["trades"] if t["side"] in ("SELL", "COVER")]
    tps = sum("Take-profit" in t["reason"] for t in closed)
    stops = sum("Stop-loss" in t["reason"] for t in closed)
    print(f"Exits: {tps} hit the 1.5R target, {stops} hit the stop (the original stop or break-even)")
    print("\nBacktest on past prices: a sanity check, not a promise. Leverage multiplies losses too.")
