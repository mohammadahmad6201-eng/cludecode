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
from a simple rules-based bot that trades with paper (pretend) money.

The bot proposes a BUY or SELL. Your job is to approve or veto it based on the \
recent price data provided. Consider trend strength, volatility, whether the \
move looks like noise or a real breakout/breakdown, and recent support or \
resistance levels.

Guidelines:
- Approving a SELL that exits a position is low-risk; veto it only with a clear reason.
- Be more skeptical of BUY signals in a strong downtrend.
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


def review_signal(signal: Signal, candles: list[Candle], holding: bool, s: Settings) -> Decision:
    client = anthropic.Anthropic()
    change_24 = (candles[-1].close / candles[-25].close - 1) * 100 if len(candles) > 25 else 0.0
    user_msg = f"""Pair: {s.pair}, candle size: {s.candle_minutes} minutes.
Proposed action: {signal.action} at {signal.price:.2f}
Rule reason: {signal.reason}
Fast MA ({s.fast_ma}): {signal.fast_ma:.2f}   Slow MA ({s.slow_ma}): {signal.slow_ma:.2f}
RSI ({s.rsi_period}): {signal.rsi:.1f}
Change over last 24 candles: {change_24:+.2f}%
Currently holding a position: {holding}

Most recent candles (oldest first):
{_summarise(candles)}

Should the bot take this trade?"""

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
