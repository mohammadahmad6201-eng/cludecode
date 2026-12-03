"""All the settings for the bot live here. Change these numbers to experiment.

Nothing in this project can trade real money: orders only go to the
paper (pretend) broker in paper_broker.py.
"""

from dataclasses import dataclass


@dataclass
class Settings:
    # --- What to trade -------------------------------------------------
    # Kraken pair name. Examples: "XBTUSD" (Bitcoin), "ETHUSD" (Ethereum),
    # "SOLUSD" (Solana).
    pair: str = "XBTUSD"
    # Candle size in minutes. Kraken allows 1, 5, 15, 30, 60, 240, 1440.
    candle_minutes: int = 60

    # --- Strategy (moving-average crossover + RSI filter) --------------
    fast_ma: int = 10          # short moving average length (candles)
    slow_ma: int = 30          # long moving average length (candles)
    rsi_period: int = 14
    rsi_overbought: float = 70  # don't buy when RSI is above this
    rsi_oversold: float = 30    # don't sell into a crash when RSI is below this

    # --- Risk management ----------------------------------------------
    starting_cash: float = 10_000.0   # pretend dollars
    position_size_pct: float = 0.25   # use 25% of the account per trade
    stop_loss_pct: float = 0.03       # sell if price falls 3% below entry
    take_profit_pct: float = 0.06     # sell if price rises 6% above entry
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
    state_file: str = "data/paper_account.json"
    trade_log_file: str = "data/trades.csv"


SETTINGS = Settings()
