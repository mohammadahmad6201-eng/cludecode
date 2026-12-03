from trading_bot.config import Settings
from trading_bot.market_data import Candle
from trading_bot.paper_broker import PaperBroker
from trading_bot.strategy import generate_signal, rsi
from trading_bot.backtest import run_backtest


def settings():
    return Settings(fast_ma=3, slow_ma=5, rsi_period=3, use_ai=False)


def test_rsi_bounds():
    assert rsi([1, 2, 3, 4, 5], 3) == 100.0
    assert rsi([5, 4, 3, 2, 1], 3) == 0.0


def test_buy_on_upward_cross():
    # falling then a sharp rise -> fast MA crosses above slow MA
    closes = [10, 9, 8, 7, 6, 5, 5, 5, 9]
    sig = generate_signal(closes, settings())
    assert sig.action in ("BUY", "HOLD")  # HOLD only if RSI filter blocks it
    s = settings(); s.rsi_overbought = 101
    assert generate_signal(closes, s).action == "BUY"


def test_sell_on_downward_cross():
    s = settings(); s.rsi_oversold = -1
    closes = [1, 2, 3, 4, 5, 6, 6, 6, 2]
    assert generate_signal(closes, s).action == "SELL"


def test_broker_round_trip_and_fees():
    s = settings()
    b = PaperBroker(s, persist=False)
    b.buy(100.0, 0, "test")
    assert b.account.coins > 0 and b.account.cash < s.starting_cash
    assert b.buy(100.0, 0, "again") is None  # one position at a time
    t = b.sell(110.0, 0, "test")
    assert t["pnl"] > 0
    assert b.account.coins == 0


def test_stop_loss():
    s = settings()
    b = PaperBroker(s, persist=False)
    b.buy(100.0, 0, "test")
    assert b.check_stops(99.0, 0) is None
    t = b.check_stops(96.0, 0)
    assert t and "Stop-loss" in t["reason"] and t["pnl"] < 0


def test_backtest_runs_on_synthetic_data():
    import math
    candles = [Candle(i * 3600, 0, 0, 0, 100 + 10 * math.sin(i / 5), 1) for i in range(200)]
    s = settings(); s.rsi_overbought = 101; s.rsi_oversold = -1
    r = run_backtest(candles, s)
    assert r["closed_trades"] > 0
    assert r["final_equity"] > 0
