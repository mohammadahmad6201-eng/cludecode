"""What the bot does on each new candle. Used by BOTH the backtest and the
live bot, so a backtest replays exactly the same rules the live bot follows.
"""

from typing import Callable

from .config import Settings
from .paper_broker import PaperBroker
from .strategy import Signal, generate_signal

# approve(signal, side) -> (approved: bool, info: dict | None)
Approver = Callable[[Signal, str], tuple[bool, dict | None]]


def on_new_candle(broker: PaperBroker, candles, s: Settings, approve: Approver | None = None) -> dict:
    """Act on the newest finished candle. Returns a summary of what happened."""
    c = candles[-1]
    a = broker.account
    out = {"signal": None, "bias": None, "reason": None, "trades": [], "ai": None, "note": None,
           "indicators": {}}

    # 1) Shorts pay a borrowing fee for the time they were held.
    broker.charge_funding(c.close, s.candle_minutes / 1440)

    # 2) Did the price hit our stop-loss / take-profit during this candle?
    if t := broker.check_stops(c.low, c.high, c.open, c.time):
        out["trades"].append(t)

    # 3) What does the daily bias say?
    sig = generate_signal(candles, s)
    out.update(signal=sig.action, bias=sig.bias, reason=sig.reason, indicators=sig.indicators)
    want = {"LONG": "long", "SHORT": "short"}.get(sig.action, "")

    # After a stop-loss we sit out until the bias flips (if that setting is on).
    if a.wait_for_flip and a.wait_for_flip != want:
        a.wait_for_flip = ""
    if a.wait_for_flip == want and want:
        out["note"] = f"Stopped out of this {want}; waiting for the bias to flip before re-entering"
        return out

    if a.side == want:
        return out  # already positioned the right way

    # 4) Bias says we're on the wrong side (or flat): close first, then open.
    if a.side:
        out["trades"].append(broker.close(c.close, c.time, f"Bias flipped: {sig.reason}"))
    if not want:
        return out

    if approve is not None:
        ok, info = approve(sig, want)
        out["ai"] = info
        if not ok:
            out["note"] = (info or {}).get("note") or f"New {want} skipped by Claude"
            return out
    if t := broker.open(want, c.close, c.time, sig.reason):
        out["trades"].append(t)
    return out
