"""Writes STATUS.md: a status page with charts that GitHub shows in the repo.

    python -m trading_bot report

The cloud bot runs this after every check, so you can follow the bot on
github.com or in the GitHub mobile app. Charts are plain SVG images.
"""

import csv
import json
import os
from datetime import datetime, timezone
from html import escape

from .config import PROJECT_DIR, Settings
from .market_data import fetch_candles
from .paper_broker import PaperBroker
from .strategy import generate_signal, sma

STATUS_FILE = os.path.join(PROJECT_DIR, "STATUS.md")
STATUS_DIR = os.path.join(PROJECT_DIR, "status")
PAIR_LABEL = {"XBTUSD": "BTC/USD", "ETHUSD": "ETH/USD", "SOLUSD": "SOL/USD"}

UP, DOWN, MUTED, LINE, GRID = "#1a9e8f", "#e0473f", "#8a94a8", "#8b5cf6", "#d0d5de"


def _money(v: float, signed: bool = False) -> str:
    s = f"${abs(v):,.2f}"
    if signed:
        return ("+" if v > 0 else "−" if v < 0 else "") + s
    return ("−" if v < 0 else "") + s


def _pct(v: float) -> str:
    return ("+" if v > 0 else "−" if v < 0 else "") + f"{abs(v):.2f}%"


def _date(ts: int, with_time: bool = False) -> str:
    fmt = "%Y-%m-%d %H:%M UTC" if with_time else "%Y-%m-%d"
    return datetime.fromtimestamp(ts, timezone.utc).strftime(fmt)


def _read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _read_activity(path, n):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        lines = f.readlines()[-n:]
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


# ---------------------------------------------------------------------------
# SVG charts (no extra libraries needed)
# ---------------------------------------------------------------------------
W, H, PAD_L, PAD_R, PAD_T, PAD_B = 800, 300, 12, 78, 14, 26


def _scale(lo, hi):
    if hi == lo:
        hi, lo = hi * 1.01 + 1, lo * 0.99 - 1
    pad = (hi - lo) * 0.06
    lo, hi = lo - pad, hi + pad
    return lo, hi, lambda v: PAD_T + (hi - v) / (hi - lo) * (H - PAD_T - PAD_B)


def _axis(lo, hi, ys, fmt):
    out = []
    for i in range(5):
        v = lo + (hi - lo) * i / 4
        y = ys(v)
        out.append(f'<line x1="{PAD_L}" x2="{W - PAD_R}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}" stroke-width="1"/>')
        out.append(f'<text x="{W - PAD_R + 6}" y="{y + 4:.1f}" font-size="12" fill="{MUTED}">{escape(fmt(v))}</text>')
    return out


def _svg(body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
            f'font-family="Segoe UI, Helvetica, Arial, sans-serif" role="img" aria-label="{escape(title)}">'
            f'<rect width="{W}" height="{H}" fill="#ffffff"/>' + "".join(body) + "</svg>")


def price_chart_svg(all_candles, s: Settings, trades, show: int = 120) -> str:
    closes_all = [c.close for c in all_candles]
    offset = max(0, len(all_candles) - show)
    candles = all_candles[offset:]
    n = len(candles)
    lo = min(c.low for c in candles)
    hi = max(c.high for c in candles)
    # the average uses ALL history, so the line covers the whole chart
    ma = [sma(closes_all[: offset + i + 1], s.bias_ma) if offset + i + 1 >= s.bias_ma else None
          for i in range(n)]
    lo = min([lo] + [m for m in ma if m])
    hi = max([hi] + [m for m in ma if m])
    lo, hi, ys = _scale(lo, hi)
    step = (W - PAD_L - PAD_R) / n
    xs = lambda i: PAD_L + step * (i + 0.5)
    body = _axis(lo, hi, ys, lambda v: f"{v:,.0f}")
    for i, c in enumerate(candles):
        col = UP if c.close >= c.open else DOWN
        x = xs(i)
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{ys(c.high):.1f}" y2="{ys(c.low):.1f}" stroke="{col}" stroke-width="1"/>')
        top, bot = ys(max(c.open, c.close)), ys(min(c.open, c.close))
        body.append(f'<rect x="{x - step * 0.35:.1f}" y="{top:.1f}" width="{step * 0.7:.1f}" height="{max(1, bot - top):.1f}" fill="{col}"/>')
    pts = " ".join(f"{xs(i):.1f},{ys(m):.1f}" for i, m in enumerate(ma) if m)
    if pts:
        body.append(f'<polyline points="{pts}" fill="none" stroke="{LINE}" stroke-width="2"/>')
    # trade markers
    first, period = candles[0].time, (candles[1].time - candles[0].time) if n > 1 else 86400
    marks = {"BUY": ("▲ LONG", UP, 1), "SHORT": ("▼ SHORT", DOWN, -1), "SELL": ("● close", MUTED, -1), "COVER": ("● close", MUTED, 1)}
    for t in trades:
        ts = int(float(t["ts"])) if t.get("ts") else None
        if ts is None or ts < first:
            continue
        i = min(n - 1, int((ts - first) // period))
        label, col, below = marks.get(t["side"], ("?", MUTED, 1))
        y = ys(candles[i].low) + 16 if below > 0 else ys(candles[i].high) - 8
        body.append(f'<text x="{xs(i):.1f}" y="{y:.1f}" font-size="11" font-weight="700" fill="{col}" text-anchor="middle">{escape(label)}</text>')
    body.append(f'<text x="{PAD_L}" y="{H - 8}" font-size="12" fill="{MUTED}">{_date(candles[0].time)}</text>')
    body.append(f'<text x="{W - PAD_R}" y="{H - 8}" font-size="12" fill="{MUTED}" text-anchor="end">{_date(candles[-1].time)}</text>')
    body.append(f'<text x="{PAD_L + 4}" y="{PAD_T + 12}" font-size="12" fill="{LINE}" font-weight="700">— MA {s.bias_ma} (daily bias line)</text>')
    return _svg(body, "Daily price chart with the bias line and trades")


def equity_chart_svg(points, start_cash) -> str:
    vals = [v for _, v in points] + [start_cash]
    lo, hi, ys = _scale(min(vals), max(vals))
    n = len(points)
    xs = lambda i: PAD_L + (W - PAD_L - PAD_R) * (i / max(1, n - 1))
    body = _axis(lo, hi, ys, lambda v: f"${v:,.0f}")
    y0 = ys(start_cash)
    body.append(f'<line x1="{PAD_L}" x2="{W - PAD_R}" y1="{y0:.1f}" y2="{y0:.1f}" stroke="{MUTED}" stroke-dasharray="5 4"/>')
    last = points[-1][1]
    col = UP if last >= start_cash else DOWN
    pts = " ".join(f"{xs(i):.1f},{ys(v):.1f}" for i, (_, v) in enumerate(points))
    body.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2.5"/>')
    body.append(f'<text x="{PAD_L}" y="{H - 8}" font-size="12" fill="{MUTED}">{_date(points[0][0])}</text>')
    body.append(f'<text x="{W - PAD_R}" y="{H - 8}" font-size="12" fill="{MUTED}" text-anchor="end">{_date(points[-1][0])}</text>')
    body.append(f'<text x="{PAD_L + 4}" y="{y0 - 6:.1f}" font-size="12" fill="{MUTED}">start {_money(start_cash)}</text>')
    return _svg(body, "Account value over time")


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------
def write_report(s: Settings, activity_file: str, equity_file: str, candles=None) -> str:
    candles = candles or fetch_candles(s.pair, s.candle_minutes, include_partial=True)
    finished = candles[:-1]
    price = candles[-1].close
    broker = PaperBroker(s)
    a = broker.account
    trades = _read_csv(s.trade_log_file)
    closed = [t for t in trades if t["side"] in ("SELL", "COVER")]
    realized = sum(float(t["pnl"] or 0) for t in closed)
    wins = sum(1 for t in closed if float(t["pnl"] or 0) > 0)
    fees = sum(float(t["fee"] or 0) for t in trades) + a.total_funding
    equity = a.equity(price)
    total = equity - s.starting_cash
    sig = generate_signal(finished, s)
    label = PAIR_LABEL.get(s.pair, s.pair)
    now = datetime.now(timezone.utc)

    os.makedirs(STATUS_DIR, exist_ok=True)
    with open(os.path.join(STATUS_DIR, "price.svg"), "w") as f:
        f.write(price_chart_svg(candles, s, trades))
    eq_rows = _read_csv(equity_file)
    eq_points = [(int(float(r["time"])), float(r["equity"])) for r in eq_rows]
    eq_points.append((int(now.timestamp()), equity))
    with open(os.path.join(STATUS_DIR, "equity.svg"), "w") as f:
        f.write(equity_chart_svg(eq_points, s.starting_cash))

    pos_icon = {"long": "🟢 **LONG** (profits if price rises)", "short": "🔴 **SHORT** (profits if price falls)"}
    lines = [
        "# 🤖 PaperBot status",
        "",
        f"_Updated {now.strftime('%Y-%m-%d %H:%M UTC')} · paper money only · {label} · the cloud bot checks once a day after the daily close (00:00 UTC)_",
        "",
        "| | |",
        "|---|---|",
        f"| **Account value** | **{_money(equity)}** (started with {_money(s.starting_cash)}) |",
        f"| **Total P&L** | {'🟢' if total >= 0 else '🔴'} **{_money(total, True)}** ({_pct(total / s.starting_cash * 100)}) |",
        f"| Open P&L | {_money(a.unrealized_pnl(price), True)} |",
        f"| Closed P&L | {_money(realized, True)} from {len(closed)} closed trade{'s' if len(closed) != 1 else ''}"
        + (f" ({wins} won)" if closed else "") + " |",
        f"| Cash | {_money(a.cash)} |",
        f"| Fees paid | {_money(fees)}" + (f" (incl. {_money(a.total_funding)} short borrowing)" if a.total_funding else "") + " |",
        "",
        "## Position",
        "",
    ]
    if a.side:
        stop = broker.stop_price()
        upnl = a.unrealized_pnl(price)
        lines += [
            "| | |", "|---|---|",
            f"| Side | {pos_icon[a.side]} |",
            f"| Size | {a.coins:.6f} {label.split('/')[0]} ({_money(a.position_value(price))}) |",
            f"| Entry price | {_money(a.entry_price)} |",
            f"| Price now | {_money(price)} |",
            f"| Open P&L | {'🟢' if upnl >= 0 else '🔴'} {_money(upnl, True)} ({_pct(upnl / a.cost_basis * 100 if a.cost_basis else 0)}) |",
        ]
        if stop:
            lines.append(f"| Stop-loss | {_money(stop)} ({abs(price / stop - 1) * 100:.1f}% away) |")
    else:
        lines.append("No open position."
                     + (f" Stopped out of the {a.wait_for_flip}; waiting for the bias to flip." if a.wait_for_flip else ""))
    lines += [
        "",
        "## Today's daily bias",
        "",
        f"**{'▲ UP → wants LONG' if sig.bias == 'UP' else '▼ DOWN → wants SHORT'}**: "
        f"{sig.reason.split(': ', 1)[-1]}.",
        "",
    ]
    if s.bias_method == "ma" and sig.indicators:
        avg = next(iter(sig.indicators.values()))
        lines.append(f"The bias flips if the daily close {'falls' if sig.bias == 'UP' else 'rises'} past "
                     f"**{_money(avg)}** ({_pct((avg / finished[-1].close - 1) * 100)} from the last close).")
        lines.append("")
    lines += [
        "## Price (last 120 days)",
        "",
        "![Daily price chart with the bias line and trades](status/price.svg)",
        "",
        "## Account value",
        "",
        "![Account value over time](status/equity.svg)",
        "",
        "## Recent trades",
        "",
    ]
    names = {"BUY": "▲ Open long", "SELL": "● Close long", "SHORT": "▼ Open short", "COVER": "● Close short"}
    if trades:
        lines += ["| Date | Action | Price | P&L | Why |", "|---|---|---|---|---|"]
        for t in reversed(trades[-20:]):
            pnl = _money(float(t["pnl"]), True) if t["pnl"] else ""
            why = t["reason"].replace("|", "/")
            lines.append(f"| {t['time'][:10]} | {names.get(t['side'], t['side'])} | {_money(float(t['price']))} | {pnl} | {why} |")
    else:
        lines.append("No trades yet.")
    lines += ["", "## Recent checks", ""]
    acts = _read_activity(activity_file, 10)
    if acts:
        lines += ["| Checked | Bias | Did | Note |", "|---|---|---|---|"]
        for e in acts:
            did = e.get("action") or "NONE"
            note = (e.get("note") or "")
            if e.get("ai") and e["ai"].get("reasoning"):
                note = (note + " · " if note else "") + f"Claude: {e['ai']['reasoning']}"
            lines.append(f"| {_date(e['checked_at'], True)} | {e.get('bias') or ''} | "
                         f"{'nothing' if did == 'NONE' else did} | {note.replace('|', '/')} |")
    else:
        lines.append("No checks yet.")
    lines += ["", "---",
              "_This page is rewritten by the cloud bot after every run. See README.md for how it works._", ""]
    text = "\n".join(lines)
    with open(STATUS_FILE, "w") as f:
        f.write(text)
    return text
