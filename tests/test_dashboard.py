import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import trading_bot.bot as bot
import trading_bot.dashboard.server as srv
from trading_bot.config import Settings
from trading_bot.market_data import Candle
from trading_bot.paper_broker import PaperBroker

PRICE = 120.0


def _candles(*a, **k):
    closes = [100 + (i % 7) for i in range(400)]
    return [Candle(i * 86400, c, c + 1, c - 1, c, 5) for i, c in enumerate(closes)]


@pytest.fixture
def dash(tmp_path, monkeypatch):
    for name, fname in [("LAST_CANDLE_FILE", "last.json"), ("ACTIVITY_FILE", "activity.jsonl"),
                        ("EQUITY_FILE", "equity.csv")]:
        monkeypatch.setattr(bot, name, str(tmp_path / fname))
    monkeypatch.setattr(bot, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(bot, "fetch_candles", _candles)
    monkeypatch.setattr(srv, "fetch_candles", _candles)
    monkeypatch.setattr(srv, "_ticker", lambda pair: {"price": PRICE, "open_24h": 100, "change_pct": 20,
                                                       "high_24h": 121, "low_24h": 99, "fetched_at": 0})
    srv.cache._data.clear()
    s = Settings(state_file=str(tmp_path / "acct.json"), trade_log_file=str(tmp_path / "trades.csv"), use_ai=False,
                 short_fee_pct_per_day=0.0003)
    ctl = srv.BotController(s)
    server = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = server.server_address[1]
    server.RequestHandlerClass = srv.make_handler(ctl, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield s, ctl, f"http://127.0.0.1:{port}"
    ctl.stop()
    server.shutdown()


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r)


def _post(url, header=True):
    req = urllib.request.Request(url, method="POST", headers={"X-PaperBot": "1"} if header else {})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r)


def test_page_and_chart_library_served(dash):
    _, _, base = dash
    with urllib.request.urlopen(base + "/") as r:
        assert b"PaperBot" in r.read()
    with urllib.request.urlopen(base + "/static/lightweight-charts.standalone.production.js") as r:
        assert r.status == 200


def test_pnl_parts_add_up(dash):
    s, _, base = dash
    b = PaperBroker(s)
    b.open("long", 100.0, 0, "t")
    b.close(90.0, 1, "t")
    b.open("short", 110.0, 2, "t")
    b.charge_funding(110.0, 3)
    a = _get(base + "/api/overview")["account"]
    assert a["side"] == "short"
    assert a["total_pnl"] == pytest.approx(a["realized_pnl"] + a["unrealized_pnl"], abs=0.02)
    assert a["equity"] == pytest.approx(a["cash"] + a["coins"] * (2 * 110 - PRICE))
    assert a["stop_price"] == pytest.approx(110 * (1 + s.stop_loss_pct))
    assert a["closed_trades"] == 1 and a["wins"] == 0
    assert a["total_funding"] > 0


def test_other_websites_are_blocked(dash):
    _, _, base = dash
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(base + "/api/overview", headers={"Host": "evil.example:80"})
    assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(base + "/api/bot/start", header=False)
    assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(base + "/static/..%2F..%2Fconfig.py")
    assert e.value.code == 404


def test_check_now_start_stop_and_reset(dash):
    s, ctl, base = dash
    _post(base + "/api/bot/check")
    act = _get(base + "/api/activity")
    assert len(act) == 1 and act[0]["bias"] in ("UP", "DOWN")
    assert _get(base + "/api/overview")["account"]["side"] in ("long", "short")  # always in the market
    assert len(_get(base + "/api/equity")) == 1

    assert _post(base + "/api/bot/start")["running"] is True
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(base + "/api/account/reset")  # not allowed while running
    assert e.value.code == 409
    assert _post(base + "/api/bot/stop")["running"] is False

    _post(base + "/api/account/reset")
    assert _get(base + "/api/activity") == []
    assert _get(base + "/api/overview")["account"]["equity"] == s.starting_cash
