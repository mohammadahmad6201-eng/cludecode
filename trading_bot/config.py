"""All the settings for the bot live here. Change these numbers to experiment.

Nothing in this project can trade real money: orders only go to the
paper (pretend) broker in paper_broker.py.
"""

import os
from dataclasses import dataclass

# Project folder (one level above this file), so data files always land in
# the same place no matter which folder you run the bot from.
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_DIR, "data")


@dataclass
class Settings:
    # --- What to trade -------------------------------------------------
    # Kraken pair name. Examples: "XBTUSD" (Bitcoin), "ETHUSD" (Ethereum),
    # "SOLUSD" (Solana).
    pair: str = "XBTUSD"
    # Candle size in minutes. Kraken allows 1, 5, 15, 30, 60, 240, 1440.
    # 4-hour candles (240) trade ~10x less than hourly ones, which saves a lot
    # in fees. Hourly lost money in 14 of 15 coin-years in our 5-year test.
    candle_minutes: int = 240

    # --- Strategy (moving-average crossover + RSI filter) --------------
    fast_ma: int = 10          # short moving average length (candles)
    slow_ma: int = 30          # long moving average length (candles)
    rsi_period: int = 14
    rsi_overbought: float = 70  # don't buy when RSI is above this
    rsi_oversold: float = 30    # don't sell into a crash when RSI is below this
    # Trend filter: only BUY when the price is above its average over this
    # many candles (i.e. the long-term trend is up). 0 turns it off.
    trend_ma: int = 180         # 180 x 4h candles = 30 days

    # --- Risk management ----------------------------------------------
    starting_cash: float = 10_000.0   # pretend dollars
    position_size_pct: float = 0.25   # use 25% of the account per trade
    stop_loss_pct: float = 0.08       # sell if price falls 8% below entry
    # Sell if price rises this much above entry. 0 = off: let winners run
    # until the moving averages cross down (tested better than a fixed target).
    take_profit_pct: float = 0.0
    fee_pct: float = 0.0026           # Kraken taker fee (0.26%)

    # --- AI analyst (Claude) -------------------------------------------
    # When True, every BUY/SELL signal is sent to Claude for a second
    # opinion before the paper trade is placed. Needs an Anthropic API key.
    # If no key is set, the bot runs rules-only and says so.
    use_ai: bool = True
    ai_model: str = "claude-opus-5-5"
    # Claude must be at least this confident to approve a trade (0-1).
    ai_min_confidence: float = 0.6

    # --- Files ---------------------------------------------------------
    state_file: str = os.path.join(DATA_DIR, "paper_account.json")
    trade_log_file: str = os.path.join(DATA_DIR, "trades.csv")


SETTINGS = Settings()
