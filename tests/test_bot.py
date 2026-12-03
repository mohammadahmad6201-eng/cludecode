import json
import math

import httpx2 as httpx
import pytest

import trading_bot.ai_analyst as ai_analyst
import trading_bot.bot as bot
from trading_bot.backtest import run_backtest
from trading_bot.config import Settings
from trading_bot.market_data import Candle
from trading_bot.paper_broker import PaperBroker
from trading_bot.strategy import generate_signal, rsi


def settings(tmp_path=None, **kw):
    base = dict(fast_ma=3, slow_ma=5, rsi_period=3, trend_ma=0,
                stop_loss_pct=0.03, take_profit_pct=0.06, use_ai=False)
    base.update(kw)
    s = Settings(**base)
    if tmp_path is not None:
        s.state_file = str(tmp_path / "acct.json")
        s.trade_log_file = str(tmp_path / "trades.csv")
    return s


# --- strategy ---------------------------------------------------------------

def test_rsi_bounds():
    assert rsi([1, 2, 3, 4, 5], 3) == 100.0
    assert rsi([5, 4, 3, 2, 1], 3) == 0.0


def test_buy_on_upward_cross():
    s = settings(rsi_overbought=101)
    assert generate_signal([10, 9, 8, 7, 6, 5, 5, 5, 9], s).action == "BUY"


def test_rsi_filter_blocks_overbought_buy():
    s = settings(rsi_overbought=50)
    assert generate_signal([10, 9, 8, 7, 6, 5, 5, 5, 9], s).action == "HOLD"


def test_trend_filter_blocks_buy_in_downtrend():
    closes = [20, 19, 18, 17, 16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 5, 5, 9]
    assert generate_signal(closes, settings(rsi_overbought=101)).action == "BUY"
    assert generate_signal(closes, settings(rsi_overbought=101, trend_ma=15)).action == "HOLD"


def test_take_profit_off_by_zero():
    b = PaperBroker(settings(take_profit_pct=0), persist=False)
    b.buy(100.0, 0, "t")
    assert b.check_stops(99, 500, 100, 1) is None


def test_resample_to_4h():
    from trading_bot.market_data import resample
    hourly = [Candle(i * 3600, i, i + 0.5, i - 0.5, i + 0.2, 1) for i in range(9)]
    four = resample(hourly, 240)
    assert len(four) == 2  # the 9th hour is an incomplete group and is dropped
    assert (four[0].open, four[0].high, four[0].low, four[0].close, four[0].volume) == (0, 3.5, -0.5, 3.2, 4)


def test_sell_on_downward_cross():
    s = settings(rsi_oversold=-1)
    assert generate_signal([1, 2, 3, 4, 5, 6, 6, 6, 2], s).action == "SELL"


# --- paper broker -----------------------------------------------------------

def test_pnl_includes_both_fees():
    s = settings()
    b = PaperBroker(s, persist=False)
    b.buy(100.0, 0, "t")
    t = b.sell(100.0, 0, "t")  # same price in and out: we lose exactly both fees
    spend = s.starting_cash * s.position_size_pct
    expected = -(spend * s.fee_pct + (spend * (1 - s.fee_pct)) * s.fee_pct)
    assert t["pnl"] == pytest.approx(expected, abs=0.01)
    assert b.account.cash == pytest.approx(s.starting_cash + expected, abs=0.01)


def test_one_position_at_a_time():
    b = PaperBroker(settings(), persist=False)
    assert b.buy(100.0, 0, "t")
    assert b.buy(100.0, 0, "again") is None
    assert b.sell(110.0, 0, "t")["pnl"] > 0
    assert b.sell(110.0, 0, "again") is None


def test_stop_loss_triggers_on_intra_candle_low():
    b = PaperBroker(settings(), persist=False)
    b.buy(100.0, 0, "t")
    # closes at 99 (fine) but dipped to 96 during the candle -> stop at 97
    t = b.check_stops(candle_low=96, candle_high=100, candle_open=99.5, when=1)
    assert t and "Stop-loss" in t["reason"] and t["price"] == pytest.approx(97.0)


def test_stop_loss_gap_fills_at_open():
    b = PaperBroker(settings(), persist=False)
    b.buy(100.0, 0, "t")
    t = b.check_stops(candle_low=90, candle_high=93, candle_open=92, when=1)
    assert t["price"] == pytest.approx(92.0)  # worse than the 97 stop


def test_take_profit_and_ambiguous_candle():
    b = PaperBroker(settings(), persist=False)
    b.buy(100.0, 0, "t")
    assert "Take-profit" in b.check_stops(99, 107, 100, 1)["reason"]
    b.buy(100.0, 0, "t")
    # both levels touched in one candle -> assume the worse outcome
    assert "Stop-loss" in b.check_stops(96, 107, 100, 2)["reason"]


def test_state_persists_and_old_files_load(tmp_path):
    s = settings(tmp_path)
    b = PaperBroker(s)
    b.buy(100.0, 0, "t")
    again = PaperBroker(s)
    assert again.account.coins == pytest.approx(b.account.coins)
    # a state file saved before cost_basis existed still loads
    with open(s.state_file, "w") as f:
        json.dump({"cash": 5000, "coins": 1, "entry_price": 100}, f)
    assert PaperBroker(s).account.cash == 5000


# --- backtest ---------------------------------------------------------------

def test_backtest_runs_on_synthetic_data():
    candles = []
    for i in range(300):
        p = 100 + 10 * math.sin(i / 5)
        candles.append(Candle(i * 3600, p, p * 1.002, p * 0.998, p, 1))
    r = run_backtest(candles, settings(rsi_overbought=101, rsi_oversold=-1))
    assert r["closed_trades"] > 0
    assert r["final_equity"] > 0
    assert r["total_fees"] > 0


# --- live loop --------------------------------------------------------------

def _crossing_candles():
    closes = [10, 9, 8, 7, 6, 5, 5, 5, 9]
    return [Candle(i * 3600, c, c, c, c, 1) for i, c in enumerate(closes)]


@pytest.fixture
def live(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "LAST_CANDLE_FILE", str(tmp_path / "last.json"))
    monkeypatch.setattr(bot, "ACTIVITY_FILE", str(tmp_path / "activity.jsonl"))
    monkeypatch.setattr(bot, "EQUITY_FILE", str(tmp_path / "equity.csv"))
    monkeypatch.setattr(bot, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(bot, "fetch_candles", lambda pair, m: _crossing_candles())
    s = settings(tmp_path, rsi_overbought=101)
    return s, PaperBroker(s)


def test_live_step_buys_once_per_candle(live):
    s, b = live
    bot.step(s, b)
    assert b.account.coins > 0
    coins = b.account.coins
    bot.step(s, b)  # same candle again: must not act twice
    assert b.account.coins == coins


def test_live_step_retries_candle_after_crash(live):
    s, b = live
    real_buy = b.buy
    b.buy = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("network died"))
    with pytest.raises(RuntimeError):
        bot.step(s, b)
    assert not bot._already_processed(_crossing_candles()[-1].time)
    b.buy = real_buy
    bot.step(s, b)
    assert b.account.coins > 0  # the candle was retried, not skipped
    assert bot._already_processed(_crossing_candles()[-1].time)


def test_activity_and_equity_logged(live):
    s, b = live
    bot.step(s, b)
    events = [json.loads(l) for l in open(bot.ACTIVITY_FILE)]
    assert events[-1]["signal"] == "BUY" and events[-1]["action"] == "BUY"
    lines = open(bot.EQUITY_FILE).read().splitlines()
    assert lines[0] == "time,price,cash,coins,equity" and len(lines) == 2


# --- Claude analyst (with a fake Claude, so it costs nothing) ----------------

def _fake_claude(monkeypatch, reply: dict | None = None, status=200, stop_reason="end_turn", text=None):
    sent = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent["body"] = json.loads(request.content)
        sent["headers"] = request.headers
        if status != 200:
            return httpx.Response(status, json={"type": "error", "error": {"type": "api_error", "message": "down"}})
        body_text = text if text is not None else json.dumps(reply)
        return httpx.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": body_text}],
            "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 10},
        })

    real = ai_analyst.anthropic.Anthropic
    monkeypatch.setattr(ai_analyst.anthropic, "Anthropic", lambda: real(
        api_key="test", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler))))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    return sent


def _ai_live(live):
    s, b = live
    s.use_ai = True
    return s, b


def test_claude_approves(live, monkeypatch):
    sent = _fake_claude(monkeypatch, {"approve": True, "confidence": 0.8, "reasoning": "ok"})
    s, b = _ai_live(live)
    bot.step(s, b)
    assert b.account.coins > 0
    body = sent["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in sent["headers"]["anthropic-beta"]


def test_claude_veto_and_low_confidence_skip_trade(live, monkeypatch):
    s, b = _ai_live(live)
    _fake_claude(monkeypatch, {"approve": False, "confidence": 0.9, "reasoning": "no"})
    bot.step(s, b)
    assert b.account.coins == 0


def test_claude_low_confidence_skips(live, monkeypatch):
    s, b = _ai_live(live)
    _fake_claude(monkeypatch, {"approve": True, "confidence": 0.3, "reasoning": "meh"})
    bot.step(s, b)
    assert b.account.coins == 0


@pytest.mark.parametrize("kwargs", [
    {"status": 500},                       # Claude API down
    {"text": "not json at all"},           # garbled reply
    {"reply": {"approve": True}},          # missing fields
    {"reply": {"approve": True, "confidence": 1, "reasoning": "x"}, "stop_reason": "refusal"},
])
def test_claude_problems_never_open_a_buy(live, monkeypatch, kwargs):
    s, b = _ai_live(live)
    _fake_claude(monkeypatch, **kwargs)
    bot.step(s, b)  # must not crash
    assert b.account.coins == 0
