# Crypto Paper-Trading Bot with a Claude AI Analyst

A beginner-friendly crypto trading bot that uses **real live prices** from
Kraken and **pretend money**. It cannot trade real money.

## How it works

```
 Kraken prices ──► Rules (strategy.py) ──► BUY / SELL / HOLD
                                              │
                         only on BUY or SELL  ▼
                                    Claude AI analyst (ai_analyst.py)
                                    "approve or veto, and why?"
                                              │ approved
                                              ▼
                                    Paper broker (paper_broker.py)
                                    pretend cash + trade log
```

1. **Rules** - a moving-average crossover on 4-hour candles. When the
   short-term average price crosses above the long-term average, an uptrend
   may be starting, so the bot proposes BUY. When it crosses below, it
   proposes SELL. Two filters skip bad buys: the RSI filter skips buying
   after the price has run up too fast, and the trend filter skips buying
   while the price is below its 30-day average (a downtrend).
2. **AI analyst** - Claude reviews each BUY/SELL against the last 48 candles
   and approves or vetoes it, with a short plain-English reason. Claude only
   says yes or no. It never places trades itself.
3. **Risk limits** - each trade uses 25% of the account, with an automatic
   8% stop-loss. Stops are checked against each candle's low, like a real
   stop order.
4. **Paper broker** - tracks your pretend balance in `data/paper_account.json`
   and logs every trade to `data/trades.csv`.

## Setup

```bash
pip install -r requirements.txt
```

The AI analyst needs an Anthropic API key (from https://console.anthropic.com,
which is separate from a claude.ai subscription and billed per use).
Without a key, the bot still runs on the rules alone.

```bash
export ANTHROPIC_API_KEY=your-key-here
```

## The dashboard (start here)

```bash
python -m trading_bot dashboard
```

This opens a trading-platform style page in your browser at
http://127.0.0.1:8050 (only your own computer can open it). From there you can:

- **Start / stop the bot** and **check the market now** with buttons
- Watch the **live price chart** with the moving averages, every BUY/SELL
  marked on it, and your entry and stop-loss levels
- See your **account value, total P&L, open P&L, closed P&L, cash, position,
  win rate and fees**, updating every few seconds
- Read the **Bot brain**: what the rules say right now and why, and Claude's
  last decision
- Scroll the **activity feed** (every check the bot made) and **trade history**
- Switch to the **Backtest** tab to replay the strategy on any coin over
  3 months to 5 years

Keep the terminal window open while you use it; press Ctrl+C there to stop.

## Commands

| Command | What it does |
|---|---|
| `python -m trading_bot backtest` | Tests the rules on the last year of prices (`--days 1825` for 5 years) |
| `python -m trading_bot check` | Checks the market once and maybe places a paper trade |
| `python -m trading_bot run` | Keeps paper trading every candle until you press Ctrl+C |
| `python -m trading_bot status` | Shows your paper balance |
| `python -m trading_bot reset` | Starts over with $10,000 pretend cash |
| `python -m trading_bot dashboard` | Opens the dashboard in your browser |

Options: `--pair ETHUSD` (another coin), `--candles 60` (hourly candles),
`--no-ai` (rules only).

## Test results (Dec 2026, rules only, 5 years of BTC/ETH/SOL)

| Version | Coin-years lost money | Worst year | Trades/year | Fees/year |
|---|---|---|---|---|
| Original (1h candles, 3%/6% stops) | 14 of 15 | -27% | ~125 | ~$1,500 |
| **Current (4h, trend filter, 8% stop)** | 6 of 15 | -7% | ~13 | ~$170 |

Settings were chosen on one year of data and checked on a year they had
never seen, to avoid fooling ourselves.

What this means:
- The current version loses far less in crashes (e.g. -7% while ETH fell 67%).
- It **lags badly in bull markets**: in a year BTC rose 140%, it made +8%,
  while simply holding 25% in BTC made +35%.
- Over 5 years it roughly matches simply holding 25% in coins, with smaller
  drops. It's a safer bot, not a money machine.
- The Claude review step is tested only with fake replies so far; its real
  effect needs a live paper run with an API key.

## Changing the strategy

All settings are in `trading_bot/config.py`, with a comment on each.
After changing them, run `backtest` again to compare.

## Tests

```bash
python -m pytest
```

## Important

- This is a learning project, not financial advice.
- A backtest over a few weeks proves very little. Strategies that look good on
  past data often fail on new data.
- Paper trade for weeks before even considering real money. Never trade money
  you can't afford to lose.
