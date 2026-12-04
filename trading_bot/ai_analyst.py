"""Claude as a second opinion on each trade signal.

The rules in strategy.py decide WHEN a trade might happen. Before the paper
trade is placed, Claude looks at the recent price action and either approves
or vetoes it, with a short explanation. Claude can only say yes or no to a
trade the rules proposed. It never places orders itself.

Claude is only called when the rules produce BUY or SELL (not on every
candle), which keeps API costs low.
"""

import json
import os
from dataclasses import dataclass

import anthropic

from .config import Settings
from .market_data import Candle
from .strategy import Signal

SYSTEM_PROMPT = """You are a cautious crypto trading analyst reviewing signals \
from a simple trend-following bot that trades with paper (pretend) money.

The bot follows the daily bias: when the daily close is above its moving \
average it goes LONG (profits if price rises); when below, it goes SHORT \
(profits if price falls). It is about to open a new position. Approve or veto \
it based on the recent daily price data provided. Consider trend strength, \
volatility, whether the move across the average looks like noise or a real \
trend change, and recent support or resistance levels.

Guidelines:
- The bot is designed to follow the trend; veto only with a clear reason, \
such as a likely false break in choppy, sideways prices.
- Give a confidence between 0 and 1 for your decision.
- Keep the reasoning to 2-3 plain-English sentences a beginner can follow."""

DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "approve": {"type": "boolean"},
        "confidence": {"type": "number"},
        "reasoning": {"type": "string"},
    },
    "required": ["approve", "confidence", "reasoning"],
    "additionalProperties": False,
}


@dataclass
class Decision:
    approve: bool
    confidence: float
    reasoning: str


def ai_available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _summarise(candles: list[Candle], n: int = 48) -> str:
    rows = ["time_utc,open,high,low,close,volume"]
    for c in candles[-n:]:
        rows.append(f"{c.time},{c.open:.2f},{c.high:.2f},{c.low:.2f},{c.close:.2f},{c.volume:.2f}")
    return "\n".join(rows)


def review_signal(signal: Signal, candles: list[Candle], side: str, s: Settings) -> Decision:
    """Ask Claude whether to open a new `side` ("long" or "short") position."""
    client = anthropic.Anthropic()
    change_7 = (candles[-1].close / candles[-8].close - 1) * 100 if len(candles) > 8 else 0.0
    change_30 = (candles[-1].close / candles[-31].close - 1) * 100 if len(candles) > 31 else 0.0
    indicators = "\n".join(f"{k}: {v:.2f}" for k, v in signal.indicators.items()) or "(none)"
    user_msg = f"""Pair: {s.pair}, candle size: {s.candle_minutes} minutes.
Proposed action: open a {side.upper()} at {signal.price:.2f}
Daily bias: {signal.bias}. Rule reason: {signal.reason}
{indicators}
Change over last 7 candles: {change_7:+.2f}%
Change over last 30 candles: {change_30:+.2f}%
Stop-loss: {s.stop_loss_pct:.0%} against the position.

Most recent candles (oldest first):
{_summarise(candles)}

Should the bot open this {side}?"""

    response = client.beta.messages.create(
        model=s.ai_model,
        max_tokens=16000,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_msg}],
        output_config={
            "effort": "medium",
            "format": {"type": "json_schema", "schema": DECISION_SCHEMA},
        },
        # If the model declines for safety reasons, retry on a fallback model.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )

    if response.stop_reason == "refusal":
        return Decision(False, 0.0, "Claude declined to review this signal; skipping trade.")
    if response.stop_reason == "max_tokens":
        return Decision(False, 0.0, "Claude's answer was cut off; skipping trade to be safe.")

    text = next((b.text for b in response.content if b.type == "text"), None)
    if text is None:
        raise ValueError("Claude's reply had no text")
    data = json.loads(text)  # raises ValueError if it isn't valid JSON
    confidence = min(1.0, max(0.0, float(data["confidence"])))
    return Decision(bool(data["approve"]), confidence, str(data["reasoning"]))
