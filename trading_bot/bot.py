"""The live paper-trading loop: real prices, pretend money."""

import json
import os
import time
from datetime import datetime, timezone

import anthropic

from .ai_analyst import ai_available, review_signal
from .config import DATA_DIR, Settings
from .market_data import fetch_candles
from .paper_broker import PaperBroker
from .engine import on_new_candle

LAST_CANDLE_FILE = os.path.join(DATA_DIR, "last_candle.json")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _already_processed(candle_time: int) -> bool:
    if not os.path.exists(LAST_CANDLE_FILE):
        return False
    with open(LAST_CANDLE_FILE) as f:
        return json.load(f).get("time") == candle_time


def _mark_processed(candle_time: int) -> None:
    os.makedirs(os.path.dirname(LAST_CANDLE_FILE), exist_ok=True)
    with open(LAST_CANDLE_FILE, "w") as f:
        json.dump({"time": candle_time}, f)


ACTIVITY_FILE = os.path.join(DATA_DIR, "activity.jsonl")
EQUITY_FILE = os.path.join(DATA_DIR, "equity.csv")


def _log_activity(event: dict) -> None:
    """One line per bot check, so the dashboard can show what the bot thought."""
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(ACTIVITY_FILE, "a") as f:
        f.write(json.dumps(event) + "\n")


def _log_equity(when: int, price: float, broker: PaperBroker) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    new_file = not os.path.exists(EQUITY_FILE)
    a = broker.account
    with open(EQUITY_FILE, "a") as f:
        if new_file:
            f.write("time,price,cash,coins,equity\n")
        f.write(f"{when},{price:.2f},{a.cash:.2f},{a.coins:.8f},{a.equity(price):.2f}\n")


def step(s: Settings, broker: PaperBroker) -> None:
    """Check the market once and act on the newest finished candle."""
    candles = fetch_candles(s.pair, s.candle_minutes)
    latest = candles[-1]
    price = latest.close
    a = broker.account
    print(f"[{_now()}] {s.pair} close ${price:,.2f} | cash ${a.cash:,.2f}, "
          f"coins {a.coins:.6f}, equity ${a.equity(price):,.2f}")

    if _already_processed(latest.time):
        print("  No new candle since last check.")
        return

    event = {"time": latest.time, "checked_at": int(time.time()), "pair": s.pair,
             "price": price, "signal": None, "reason": None, "ai": None,
             "action": "NONE", "note": None}
    try:
        _act_on_candle(s, broker, candles, event)
    except Exception as e:
        event["note"] = f"Error: {e}"
        _log_activity(event)
        raise
    _log_activity(event)
    _log_equity(latest.time, price, broker)
    # Only mark the candle as done once we've fully acted on it, so a crash
    # halfway through means we retry it next time instead of skipping it.
    _mark_processed(latest.time)


def _claude_approver(s: Settings, candles):
    """Returns the function the engine calls before opening a new position."""
    if not s.use_ai:
        return None
    if not ai_available():
        def no_key(sig, side):
            print("  (No ANTHROPIC_API_KEY set, so trading on rules only.)")
            return True, None
        return no_key

    def approve(sig, side):
        try:
            d = review_signal(sig, candles, side, s)
        except (anthropic.APIError, ValueError, KeyError, StopIteration) as e:
            # Fail safe: never open a new position blind.
            print(f"  Claude review failed ({type(e).__name__}: {e}). Skipping new {side} to be safe.")
            return False, {"error": f"{type(e).__name__}: {e}",
                           "note": f"Claude unavailable, new {side} skipped to be safe"}
        verdict = "APPROVED" if d.approve else "VETOED"
        print(f"  Claude {verdict} {side} (confidence {d.confidence:.0%}): {d.reasoning}")
        info = {"approve": d.approve, "confidence": d.confidence, "reasoning": d.reasoning}
        ok = d.approve and d.confidence >= s.ai_min_confidence
        if not ok:
            info["note"] = f"New {side} skipped by Claude"
        return ok, info
    return approve


def _act_on_candle(s: Settings, broker: PaperBroker, candles, event: dict) -> None:
    out = on_new_candle(broker, candles, s, _claude_approver(s, candles))
    print(f"  Daily bias: {out['bias']} -> wants {out['signal']} ({out['reason']})")
    for t in out["trades"]:
        pnl = "" if t["pnl"] is None else f" (P&L ${t['pnl']:+,.2f})"
        print(f"  >>> PAPER {t['side']} {t['coins']:.6f} @ ${t['price']:,.2f}{pnl}: {t['reason']}")
    if out["note"]:
        print(f"  {out['note']}")
    event.update(signal=out["signal"], bias=out["bias"], reason=out["reason"], ai=out["ai"],
                 note=out["note"], action=" + ".join(t["side"] for t in out["trades"]) or "NONE",
                 position=broker.account.side or "flat")
    if out["ai"] and "note" in out["ai"]:
        event["ai"] = {k: v for k, v in out["ai"].items() if k != "note"}


def seconds_until_next_check(s: Settings) -> float:
    period = s.candle_minutes * 60
    return period - (time.time() % period) + 15  # just after the next candle closes


def run_forever(s: Settings, stop_event=None, broker: PaperBroker | None = None, lock=None) -> None:
    """Paper trade every candle until Ctrl+C (or until stop_event is set by the dashboard)."""
    import contextlib
    import threading

    stop_event = stop_event or threading.Event()
    lock = lock or contextlib.nullcontext()
    broker = broker or PaperBroker(s)
    print(f"Paper trading {s.pair} on {s.candle_minutes}-min candles. Press Ctrl+C to stop.")
    while not stop_event.is_set():
        try:
            with lock:
                step(s, broker)
        except Exception as e:  # keep running through network blips
            print(f"[{_now()}] Error: {e}. Retrying next cycle.")
        wait = seconds_until_next_check(s)
        print(f"  Next check in {wait / 60:.0f} min.\n")
        stop_event.wait(wait)
