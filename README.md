# Crypto Paper-Trading Bot with a Claude AI Analyst

A beginner-friendly crypto trading bot that uses **real live prices** from
Kraken and **pretend money**. It cannot trade real money.

## Strategy: follow the daily bias

The bot is always in the market, on the side of the trend:

- **Daily bias UP** (the daily close is above its 50-day average) → **LONG**:
  it profits if the price rises.
- **Daily bias DOWN** (the daily close is below its 50-day average) → **SHORT**:
  it profits if the price falls.
- When the bias flips, it closes the position and takes the other side.

It checks once a day, when the daily candle closes (00:00 UTC).

```
 Kraken daily prices ──► Daily bias (strategy.py) ──► LONG / SHORT
                                                       │
                              before each new position ▼
                                       Claude AI analyst (ai_analyst.py)
                                       "approve or veto, and why?"
                                                       │ approved
                                                       ▼
                                       Paper broker (paper_broker.py)
                                       pretend cash, longs and shorts, trade log
```

- **Claude** reviews each new long or short and approves or vetoes it with a
  short plain-English reason. Closing a position when the bias flips never
  waits for Claude. Claude never places trades itself.
- **Risk limits:** each position uses 25% of the account, with an 8%
  stop-loss. After a stop-loss, the bot waits for the bias to flip before
  trading that direction again.
- **Realistic costs:** 0.26% fee per trade, plus 0.03% per day for borrowing
  coins while short.

## Running 24/7 in the cloud (free)

The bot runs on GitHub every day, even when your computer is off:

- **`.github/workflows/paper-trade.yml`** runs `python -m trading_bot check`
  at 00:07 UTC (just after the daily close), with a backup run at 06:07 UTC.
- After each run it saves the account (`data/`) and rewrites
  **[STATUS.md](STATUS.md)**: balance, P&L, position, today's bias, a price chart
  with your trades, an account-value chart and recent trades.
- **Follow it** by opening `STATUS.md` in the repo on github.com or in the
  GitHub mobile app.
- **Run it now:** Actions tab → "Paper trade (daily)" → "Run workflow".
- **Claude reviews (optional):** add an `ANTHROPIC_API_KEY` secret under
  Settings → Secrets and variables → Actions.
- **Start over:** delete the files in `data/` (except `history/`) and commit.

The cloud account and the dashboard on your own computer are separate
pretend accounts. The cloud one is the one that runs 24/7.

## The dashboard (start here)

```bash
python -m trading_bot dashboard
```

This opens a trading-platform style page in your browser at
http://127.0.0.1:8050 (only your own computer can open it). From there you can:

- **Start / stop the bot** and **check the market now** with buttons
- Watch the **daily price chart** with the 50-day average (the bias line),
  every long and short marked on it, and your entry and stop-loss levels
- See your **account value, total P&L, open P&L, closed P&L, cash, position
  (LONG / SHORT), win rate and fees**, updating every few seconds
- Read the **Bot brain**: today's bias, why, how far the price must move for
  it to flip, and Claude's last decision
- Scroll the **activity feed** (every check the bot made) and **trade history**
- Switch to the **Backtest** tab to replay the strategy on any coin over
  3 months to 10 years

Keep the terminal window open while you use it; press Ctrl+C there to stop.
The bot only runs while the dashboard is open and the computer is awake.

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
| `python -m trading_bot dashboard` | Opens the dashboard in your browser |
| `python -m trading_bot backtest` | Tests the strategy on the last year (`--days 3650` for 10 years) |
| `python -m trading_bot check` | Checks the market once and opens/flips a position if needed |
| `python -m trading_bot run` | Keeps paper trading once a day until you press Ctrl+C |
| `python -m trading_bot status` | Shows your paper position and balance |
| `python -m trading_bot reset` | Starts over with $10,000 pretend cash |

Options: `--pair ETHUSD` (another coin), `--no-ai` (rules only).

## Changing the strategy

All settings are in `trading_bot/config.py`, with a comment on each:
`bias_method` (`"ma"`, `"ema_cross"` or `"prev_day"`), `bias_ma` (the average
length), `allow_short`, `stop_loss_pct` and more. After changing them, run a
backtest to compare.

## Test results (Dec 2026, rules only, daily candles since 2016)

Each "daily bias" rule was chosen using data up to the end of 2022, then
checked on 2023 to Dec 2026, which the choice never saw.

| Daily bias rule | Result on 2023–2026 |
|---|---|
| Yesterday's candle green/red | **Lost 19–26% per year** (trades almost daily; fees eat it) |
| **Close vs 50-day average (current)** | **+10.7% / year BTC, +13.1% ETH, +13.6% SOL** |
| Close vs 200-day average | +5% / year on BTC and ETH |

For comparison, holding 25% of the account in each coin made +12.9% / year
(BTC), +2.2% (ETH) and +25.5% (SOL) over the same period.

What this means:
- It made money on all three coins in the unseen years, with about 20
  trades a year and worst drops of 15–37%.
- Only about 1 in 4 trades wins. That's normal for trend following: many
  small losses when the price chops around the average, and a few big wins
  when a trend runs.
- Shorts help most in crashes (2022) and cost money in strong bull markets.
  Set `allow_short = False` to go to cash instead of shorting.
- Over 2023–2026 it didn't beat simply holding Bitcoin or Solana. A backtest
  is a sanity check, not a promise.

## FVG scalping test (research)

`trading_bot/scalp.py` holds a 15-minute FVG scalping setup filtered by the
daily bias (see the file for the exact rules). Test it on Bitcoin, gold or
the Nasdaq 100, at several trading-cost levels, with and without leverage:

```bash
python -m trading_bot backtest-scalp --market gold --year 2025 --cash 500
python -m trading_bot backtest-scalp --market nasdaq --year 2025 --cash 500
python -m trading_bot backtest-scalp --market btc --year 2025 --cash 500
```

Gold and Nasdaq prices come from Dukascopy's free historical feed. The first
run downloads a year of minute data (a few minutes) and saves it for next
time; if the feed is busy, just run the command again and it continues.

## Tests

```bash
python -m pytest
```

## Important

- This is a learning project, not financial advice.
- Shorting on a real exchange needs a margin or futures account, has its own
  risks (losses can exceed the position if the price rockets), and borrowing
  costs vary.
- Paper trade for weeks before even considering real money. Never trade money
  you can't afford to lose.
