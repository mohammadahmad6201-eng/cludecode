"""The dashboard: a small web server on your own computer.

    python -m trading_bot dashboard

Then open http://127.0.0.1:8050 in your browser (it opens automatically).
Only your own computer can reach it.
"""

import csv
import json
import os
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .. import bot
from ..ai_analyst import ai_available
from ..backtest import run_backtest
from ..config import SETTINGS, Settings
from ..market_data import fetch_candles, fetch_history
from ..paper_broker import PaperBroker
from ..strategy import generate_signal, warmup_candles

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
PAIRS = {"XBTUSD": "BTC/USD", "ETHUSD": "ETH/USD", "SOLUSD": "SOL/USD"}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
class TTLCache:
    """Remember slow network answers for a few seconds."""

    def __init__(self):
        self._data, self._lock = {}, threading.Lock()

    def get(self, key, ttl, fn):
        with self._lock:
            hit = self._data.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        value = fn()
        with self._lock:
            self._data[key] = (time.time(), value)
        return value


cache = TTLCache()


def _ma_series(candles, length):
    closes = [c.close for c in candles]
    out = []
    for i in range(length - 1, len(closes)):
        out.append({"time": candles[i].time, "value": round(sum(closes[i - length + 1:i + 1]) / length, 4)})
    return out


def _ema_series(candles, length):
    closes = [c.close for c in candles]
    if len(closes) < length:
        return []
    k = 2 / (length + 1)
    e = sum(closes[:length]) / length
    out = [{"time": candles[length - 1].time, "value": round(e, 4)}]
    for c in candles[length:]:
        e = c.close * k + e * (1 - k)
        out.append({"time": c.time, "value": round(e, 4)})
    return out


def _indicator_lines(candles, s: Settings):
    """The line(s) the daily-bias rule looks at, for drawing on the chart."""
    if s.bias_method == "ma":
        return [{"name": f"MA {s.bias_ma}", "color": "trend", "data": _ma_series(candles, s.bias_ma)}]
    if s.bias_method == "ema_cross":
        return [{"name": f"EMA {s.fast_ema}", "color": "fast", "data": _ema_series(candles, s.fast_ema)},
                {"name": f"EMA {s.slow_ema}", "color": "slow", "data": _ema_series(candles, s.slow_ema)}]
    return []


def _candles_payload(candles, s: Settings):
    return {
        "candles": [{"time": c.time, "open": c.open, "high": c.high, "low": c.low,
                     "close": c.close, "volume": c.volume} for c in candles],
        "lines": _indicator_lines(candles, s),
    }


def _read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _ticker(pair):
    def load():
        q = urllib.parse.urlencode({"pair": pair})
        with urllib.request.urlopen(f"https://api.kraken.com/0/public/Ticker?{q}", timeout=10) as r:
            d = json.load(r)
        if d.get("error"):
            raise RuntimeError(d["error"])
        t = next(iter(d["result"].values()))
        last, open_ = float(t["c"][0]), float(t["o"])
        return {"price": last, "open_24h": open_, "change_pct": (last / open_ - 1) * 100,
                "high_24h": float(t["h"][1]), "low_24h": float(t["l"][1]), "fetched_at": int(time.time())}
    return cache.get(("ticker", pair), 1, load)


# ---------------------------------------------------------------------------
# The bot runs in a background thread so you can start/stop it from the page
# ---------------------------------------------------------------------------
class BotController:
    def __init__(self, s: Settings):
        self.s = s
        self.lock = threading.Lock()  # one bot action at a time
        self.thread = None
        self.stop_event = threading.Event()
        self.started_at = None

    @property
    def running(self):
        # Once Stop is pressed we report "stopped" right away, even if the
        # thread is still finishing its current check.
        return bool(self.thread and self.thread.is_alive() and not self.stop_event.is_set())

    def start(self):
        if self.running:
            return
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=bot.run_forever, args=(self.s, self.stop_event, None, self.lock), daemon=True)
        self.started_at = int(time.time())
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.started_at = None
        if self.thread:
            self.thread.join(timeout=2)

    def check_now(self):
        with self.lock:
            bot.step(self.s, PaperBroker(self.s))

    def reset(self):
        with self.lock:
            for f in (self.s.state_file, self.s.trade_log_file, bot.LAST_CANDLE_FILE,
                      bot.ACTIVITY_FILE, bot.EQUITY_FILE):
                if os.path.exists(f):
                    os.remove(f)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
def api_overview(ctl: BotController):
    s = ctl.s
    acct = PaperBroker(s, persist=False)
    acct.account = PaperBroker(s).account  # read the saved account
    a = acct.account
    tick = _ticker(s.pair)
    price = tick["price"]
    trades = _read_csv(s.trade_log_file)
    closed = [t for t in trades if t["side"] in ("SELL", "COVER")]
    realized = sum(_num(t["pnl"]) or 0 for t in closed)
    wins = sum(1 for t in closed if (_num(t["pnl"]) or 0) > 0)
    fees = sum(_num(t["fee"]) or 0 for t in trades)
    equity = a.equity(price)
    position_value = a.position_value(price)
    # Open P&L = position value now minus what we put in (incl. the entry fee
    # and short borrowing fees). So Total P&L = Closed P&L + Open P&L, always.
    unrealized = a.unrealized_pnl(price)
    stop = acct.stop_price()

    # What does the daily bias say right now? (based on the last finished candle)
    def load_signal():
        candles = fetch_candles(s.pair, s.candle_minutes)
        sig = generate_signal(candles, s)
        return {"action": sig.action, "bias": sig.bias, "reason": sig.reason,
                "indicators": sig.indicators, "candle_time": candles[-1].time,
                "candle_close": candles[-1].close,
                "change_1d": (candles[-1].close / candles[-2].close - 1) * 100}
    signal = cache.get(("signal", s.pair), 30, load_signal)

    activity = _read_activity(1)
    return {
        "pair": s.pair, "pair_label": PAIRS.get(s.pair, s.pair),
        "ticker": tick,
        "account": {
            "starting_cash": s.starting_cash, "cash": a.cash, "coins": a.coins, "side": a.side,
            "funding": a.funding, "total_funding": a.total_funding, "wait_for_flip": a.wait_for_flip,
            "entry_price": a.entry_price, "cost_basis": a.cost_basis,
            "position_value": position_value, "equity": equity,
            "total_pnl": equity - s.starting_cash,
            "total_pnl_pct": (equity / s.starting_cash - 1) * 100,
            "unrealized_pnl": unrealized,
            "unrealized_pnl_pct": (unrealized / a.cost_basis * 100) if a.cost_basis else 0.0,
            "realized_pnl": realized, "fees": fees,
            "closed_trades": len(closed), "wins": wins,
            "win_rate": (wins / len(closed) * 100) if closed else None,
            "stop_price": stop,
            "take_profit_price": (a.entry_price * (1 + s.take_profit_pct if a.side == "long" else 1 - s.take_profit_pct)
                                  if a.side and s.take_profit_pct > 0 else None),
        },
        "signal": signal,
        "bot": {
            "running": ctl.running, "started_at": ctl.started_at,
            "next_check_in": bot.seconds_until_next_check(s) if ctl.running else None,
            "last_check": activity[0]["checked_at"] if activity else None,
            "ai_enabled": s.use_ai, "ai_key": ai_available(), "ai_model": s.ai_model,
        },
        "settings": {
            "candle_minutes": s.candle_minutes, "bias_method": s.bias_method, "bias_ma": s.bias_ma,
            "fast_ema": s.fast_ema, "slow_ema": s.slow_ema, "allow_short": s.allow_short,
            "stop_loss_pct": s.stop_loss_pct, "take_profit_pct": s.take_profit_pct,
            "position_size_pct": s.position_size_pct, "fee_pct": s.fee_pct,
            "short_fee_pct_per_day": s.short_fee_pct_per_day,
        },
    }


def _read_activity(limit):
    if not os.path.exists(bot.ACTIVITY_FILE):
        return []
    with open(bot.ACTIVITY_FILE) as f:
        lines = f.readlines()[-limit:]
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def api_trades(s):
    rows = _read_csv(s.trade_log_file)
    for r in rows:
        for k in ("ts", "price", "coins", "fee", "pnl", "cash_after"):
            r[k] = _num(r.get(k))
    return rows


def api_equity(s):
    return [{"time": int(float(r["time"])), "equity": _num(r["equity"]), "price": _num(r["price"])}
            for r in _read_csv(bot.EQUITY_FILE)]


def api_candles(s):
    return cache.get(("candles", s.pair, s.candle_minutes), 15,
                     lambda: _candles_payload(fetch_candles(s.pair, s.candle_minutes, include_partial=True), s))


def api_backtest(pair, days):
    if pair not in PAIRS:
        raise ValueError("Unknown coin")
    days = max(30, min(int(days), 3650))

    def load():
        s = Settings(**{**SETTINGS.__dict__, "pair": pair, "use_ai": False})
        # Download a little extra before the period so the averages are ready
        # on its first day.
        extra = warmup_candles(s) * s.candle_minutes // 1440 + 1
        candles = fetch_history(pair, s.candle_minutes, days + extra)
        r = run_backtest(candles, s)
        warm = r["warmup"]
        first = candles[warm].close
        hold = [{"time": c.time, "value": round(s.starting_cash * (1 + s.position_size_pct * (c.close / first - 1)), 2)}
                for c in candles[warm:]]
        return {
            **_candles_payload(candles, s),
            "period_start": candles[warm].time,
            "pair": pair, "pair_label": PAIRS[pair], "days": days,
            "trades": [{**t, "ts": t["ts"]} for t in r["trades"]],
            "equity": [{"time": t, "value": round(v, 2)} for t, v in r["equity_curve"]],
            "hold_25": hold,
            "stats": {k: r[k] for k in ("start_equity", "final_equity", "bot_return_pct",
                                         "buy_and_hold_return_pct", "max_drawdown_pct", "closed_trades",
                                         "win_rate_pct", "total_fees", "total_funding", "long_pnl",
                                         "short_pnl", "time_long_pct", "time_short_pct")},
            "fair_hold_pct": r["buy_and_hold_return_pct"] * s.position_size_pct,
            "settings": {"candle_minutes": s.candle_minutes, "position_size_pct": s.position_size_pct},
        }
    return cache.get(("backtest", pair, days), 600, load)


# ---------------------------------------------------------------------------
# HTTP plumbing
# ---------------------------------------------------------------------------
def make_handler(ctl: BotController, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self):
            # Blocks other websites from talking to your dashboard (DNS rebinding).
            return self.headers.get("Host") in allowed_hosts

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, {"error": "forbidden"})
            url = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(url.query)
            try:
                if url.path in ("/", "/index.html"):
                    with open(os.path.join(STATIC_DIR, "index.html"), "rb") as f:
                        return self._send(200, f.read(), "text/html; charset=utf-8")
                if url.path.startswith("/static/"):
                    name = os.path.basename(url.path)
                    path = os.path.join(STATIC_DIR, name)
                    if not os.path.isfile(path):
                        return self._send(404, {"error": "not found"})
                    ctype = "application/javascript" if name.endswith(".js") else "text/plain"
                    with open(path, "rb") as f:
                        return self._send(200, f.read(), ctype)
                if url.path == "/api/overview":
                    return self._send(200, api_overview(ctl))
                if url.path == "/api/ticker":
                    return self._send(200, _ticker(ctl.s.pair))
                if url.path == "/api/candles":
                    return self._send(200, api_candles(ctl.s))
                if url.path == "/api/trades":
                    return self._send(200, api_trades(ctl.s))
                if url.path == "/api/equity":
                    return self._send(200, api_equity(ctl.s))
                if url.path == "/api/activity":
                    return self._send(200, _read_activity(int(q.get("limit", ["50"])[0])))
                if url.path == "/api/backtest":
                    return self._send(200, api_backtest(q.get("pair", ["XBTUSD"])[0], q.get("days", ["365"])[0]))
                return self._send(404, {"error": "not found"})
            except Exception as e:
                return self._send(502, {"error": f"{type(e).__name__}: {e}"})

        def do_POST(self):
            # Custom header required: a random website can't send it to your computer.
            if not self._host_ok() or self.headers.get("X-PaperBot") != "1":
                return self._send(403, {"error": "forbidden"})
            try:
                if self.path == "/api/bot/start":
                    ctl.start()
                elif self.path == "/api/bot/stop":
                    ctl.stop()
                elif self.path == "/api/bot/check":
                    ctl.check_now()
                elif self.path == "/api/account/reset":
                    if ctl.running:
                        return self._send(409, {"error": "Stop the bot before resetting"})
                    ctl.reset()
                else:
                    return self._send(404, {"error": "not found"})
                return self._send(200, {"ok": True, "running": ctl.running})
            except Exception as e:
                return self._send(502, {"error": f"{type(e).__name__}: {e}"})

    return Handler


def serve(port: int = 8050, open_browser: bool = True, s: Settings = SETTINGS) -> None:
    ctl = BotController(s)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(ctl, port))
    url = f"http://127.0.0.1:{port}"
    print(f"PaperBot dashboard running at {url}  (press Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.")
    finally:
        ctl.stop()
        server.server_close()
