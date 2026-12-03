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
from .strategy import generate_signal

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


def _act_on_candle(s: Settings, broker: PaperBroker, candles, event: dict) -> None:
    latest = candles[-1]
    price = latest.close
    a = broker.account

    if trade := broker.check_stops(latest.low, latest.high, latest.open, latest.time):
        print(f"  >>> PAPER {trade['side']} @ ${trade['price']:,.2f}: {trade['reason']} (P&L ${trade['pnl']:+,.2f})")
        event.update(action=trade["side"], reason=trade["reason"])
        return

    sig = generate_signal([c.close for c in candles], s)
    print(f"  Rules say: {sig.action} ({sig.reason})")
    event.update(signal=sig.action, reason=sig.reason)

    holding = a.coins > 0
    actionable = (sig.action == "BUY" and not holding) or (sig.action == "SELL" and holding)
    if not actionable:
        return

    if s.use_ai and ai_available():
        try:
            d = review_signal(sig, candles, holding, s)
        except (anthropic.APIError, ValueError, KeyError, StopIteration) as e:
            # Fail safe: don't open new positions blind, but still allow exits.
            print(f"  Claude review failed ({type(e).__name__}: {e}).")
            event["ai"] = {"error": f"{type(e).__name__}: {e}"}
            if sig.action == "BUY":
                print("  Skipping BUY to be safe.")
                event["note"] = "Claude unavailable, BUY skipped to be safe"
                return
            print("  Following the rules for this SELL.")
        else:
            verdict = "APPROVED" if d.approve else "VETOED"
            print(f"  Claude {verdict} (confidence {d.confidence:.0%}): {d.reasoning}")
            event["ai"] = {"approve": d.approve, "confidence": d.confidence, "reasoning": d.reasoning}
            if not d.approve or d.confidence < s.ai_min_confidence:
                print("  Trade skipped.")
                event["note"] = "Trade skipped by Claude"
                return
            sig.reason += f" | AI: {d.reasoning}"
    elif s.use_ai:
        print("  (No ANTHROPIC_API_KEY set, so trading on rules only.)")
        event["note"] = "No API key: rules only"

    if sig.action == "BUY":
        trade = broker.buy(price, latest.time, sig.reason)
    else:
        trade = broker.sell(price, latest.time, sig.reason)
    if trade:
        event["action"] = trade["side"]
        pnl = "" if trade["pnl"] is None else f" (P&L ${trade['pnl']:+,.2f})"
        print(f"  >>> PAPER {trade['side']} {trade['coins']:.6f} @ ${trade['price']:,.2f}{pnl}")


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
