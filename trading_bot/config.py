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
    # Candle size in minutes. The daily-bias strategy uses daily candles (1440),
    # so the bot makes one decision per day, when the daily candle closes
    # (00:00 UTC).
    candle_minutes: int = 1440

    # --- Strategy: follow the daily bias, always in the market ------------
    # How the bias is decided (see strategy.py):
    #   "ma"        - daily close above/below its bias_ma-day average
    #   "ema_cross" - fast_ema-day EMA above/below slow_ema-day EMA
    #   "prev_day"  - yesterday's candle green or red
    bias_method: str = "ma"
    bias_ma: int = 50
    fast_ema: int = 20
    slow_ema: int = 50
    allow_short: bool = True    # False = go to cash instead of shorting

    # --- Risk management ----------------------------------------------
    starting_cash: float = 10_000.0   # pretend dollars
    position_size_pct: float = 0.25   # use 25% of the account per position
    # Close the position if the price moves this much against us. 0 = off.
    stop_loss_pct: float = 0.08
    # After a stop-loss, wait for the bias to flip before trading that
    # direction again (stops the bot re-entering the same losing trade).
    wait_for_flip_after_stop: bool = True
    # Close the position if it gains this much. 0 = off (let winners run).
    take_profit_pct: float = 0.0
    fee_pct: float = 0.0026           # Kraken taker fee (0.26%)
    # Shorting means borrowing coins, which costs a small fee per day.
    # 0.03%/day (~11%/year) is a cautious estimate; it varies by exchange.
    short_fee_pct_per_day: float = 0.0003

    # --- FVG scalping (see scalp.py) -------------------------------------
    scalp_candle_minutes: int = 15
    scalp_overshoot: float = 0.5        # N must go 50% of G's size past G
    scalp_rr: float = 1.5               # take-profit = 1.5 x risk
    scalp_stop_mode: str = "fvg"        # "fvg": just past the gap; "candle1": past candle 1's wick
    scalp_stop_buffer_pct: float = 0.0  # extra room beyond the stop level (0.001 = 0.1%)
    scalp_risk_pct: float = 0.01        # lose 1% of the account if the stop is hit
    scalp_max_notional_pct: float = 1.0  # never trade more than the account (no leverage)

    # --- AI analyst (Claude) -------------------------------------------
    # When True, every NEW position (long or short) is sent to Claude for a
    # second opinion first. Closing a position when the bias flips never
    # waits for Claude. Needs an Anthropic API key.
    # If no key is set, the bot runs rules-only and says so.
    use_ai: bool = True
    ai_model: str = "claude-opus-5-5"
    # Claude must be at least this confident to approve a trade (0-1).
    ai_min_confidence: float = 0.6

    # --- Files ---------------------------------------------------------
    state_file: str = os.path.join(DATA_DIR, "paper_account.json")
    trade_log_file: str = os.path.join(DATA_DIR, "trades.csv")


SETTINGS = Settings()
