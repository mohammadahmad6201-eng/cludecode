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

1. **Rules** - a moving-average crossover. When the short-term average price
   crosses above the long-term average, an uptrend may be starting, so the
   bot proposes BUY. When it crosses below, it proposes SELL. An RSI filter
   skips buying when the price has already run up too fast.
2. **AI analyst** - Claude reviews each BUY/SELL against the last 48 candles
   and approves or vetoes it, with a short plain-English reason. Claude only
   says yes or no. It never places trades itself.
3. **Risk limits** - each trade uses 25% of the account, with an automatic
   3% stop-loss and a 6% take-profit.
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

## Commands

| Command | What it does |
|---|---|
| `python -m trading_bot backtest` | Tests the rules on the last ~30 days of prices |
| `python -m trading_bot check` | Checks the market once and maybe places a paper trade |
| `python -m trading_bot run` | Keeps paper trading every candle until you press Ctrl+C |
| `python -m trading_bot status` | Shows your paper balance |
| `python -m trading_bot reset` | Starts over with $10,000 pretend cash |

Options: `--pair ETHUSD` (another coin), `--candles 15` (15-minute candles),
`--no-ai` (rules only).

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
