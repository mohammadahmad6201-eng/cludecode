import json

import httpx2 as httpx
import pytest

import trading_bot.ai_analyst as ai_analyst
import trading_bot.bot as bot
from trading_bot.backtest import run_backtest
from trading_bot.config import Settings
from trading_bot.engine import on_new_candle
from trading_bot.market_data import Candle, resample
from trading_bot.paper_broker import PaperBroker
from trading_bot.strategy import ema, generate_signal

DAY = 86400


def settings(tmp_path=None, **kw):
    base = dict(bias_method="ma", bias_ma=5, stop_loss_pct=0.08, take_profit_pct=0.0,
                short_fee_pct_per_day=0.0, use_ai=False)
    base.update(kw)
    s = Settings(**base)
    if tmp_path is not None:
        s.state_file = str(tmp_path / "acct.json")
        s.trade_log_file = str(tmp_path / "trades.csv")
    return s


def candles_from(closes, opens=None):
    opens = opens or closes
    return [Candle(i * DAY, o, max(o, c) * 1.001, min(o, c) * 0.999, c, 1)
            for i, (o, c) in enumerate(zip(opens, closes))]


# --- daily bias ---------------------------------------------------------------

def test_ma_bias_up_and_down():
    s = settings()
    assert generate_signal(candles_from([10, 10, 10, 10, 10, 12]), s).action == "LONG"
    sig = generate_signal(candles_from([10, 10, 10, 10, 10, 8]), s)
    assert (sig.action, sig.bias) == ("SHORT", "DOWN")
    assert "MA 5" in sig.indicators


def test_shorting_off_means_flat():
    s = settings(allow_short=False)
    assert generate_signal(candles_from([10, 10, 10, 10, 10, 8]), s).action == "FLAT"


def test_ema_cross_and_prev_day():
    rising = candles_from([float(i) for i in range(1, 200)])
    assert generate_signal(rising, settings(bias_method="ema_cross", fast_ema=5, slow_ema=20)).action == "LONG"
    red = candles_from([10, 9], opens=[9, 10])
    assert generate_signal(red, settings(bias_method="prev_day")).action == "SHORT"


def test_ema_matches_definition():
    assert ema([1, 1, 1, 1], 2) == pytest.approx(1)
    assert ema([2, 4, 6], 2) == pytest.approx(5.0)  # seed 3, then 6*2/3 + 3/3


# --- paper broker: long -------------------------------------------------------

def test_long_round_trip_pnl_includes_both_fees():
    s = settings()
    b = PaperBroker(s, persist=False)
    b.open("long", 100.0, 0, "t")
    t = b.close(100.0, 0, "t")
    spend = s.starting_cash * s.position_size_pct
    expected = -(spend * s.fee_pct + spend * (1 - s.fee_pct) * s.fee_pct)
    assert t["side"] == "SELL"
    assert t["pnl"] == pytest.approx(expected, abs=0.01)
    assert b.account.cash == pytest.approx(s.starting_cash + expected, abs=0.01)


# --- paper broker: short ------------------------------------------------------

def test_short_profits_when_price_falls():
    s = settings(fee_pct=0)
    b = PaperBroker(s, persist=False)
    b.open("short", 100.0, 0, "t")
    assert b.account.equity(100.0) == pytest.approx(s.starting_cash)
    assert b.account.equity(90.0) == pytest.approx(s.starting_cash + 250)   # 25 coins x $10
    t = b.close(90.0, 1, "t")
    assert t["side"] == "COVER" and t["pnl"] == pytest.approx(250)
    assert b.account.cash == pytest.approx(s.starting_cash + 250)


def test_short_loses_when_price_rises_and_fees_count():
    s = settings(short_fee_pct_per_day=0.001)
    b = PaperBroker(s, persist=False)
    b.open("short", 100.0, 0, "t")
    paid = b.charge_funding(100.0, 1)
    assert paid > 0
    t = b.close(110.0, 1, "t")
    spend = s.starting_cash * s.position_size_pct
    coins = spend * (1 - s.fee_pct) / 100
    expected = coins * (100 - 110) - spend * s.fee_pct - coins * 110 * s.fee_pct - paid
    assert t["pnl"] == pytest.approx(expected, abs=0.01)
    assert b.account.equity(110) == pytest.approx(s.starting_cash + expected, abs=0.01)


def test_short_stop_loss_is_above_entry():
    b = PaperBroker(settings(), persist=False)
    b.open("short", 100.0, 0, "t")
    assert b.stop_price() == pytest.approx(108)
    assert b.check_stops(candle_low=95, candle_high=107, candle_open=100, when=1) is None
    t = b.check_stops(candle_low=99, candle_high=109, candle_open=100, when=2)
    assert t["side"] == "COVER" and t["price"] == pytest.approx(108) and t["pnl"] < 0
    assert b.account.wait_for_flip == "short"


def test_long_stop_gap_fills_at_open():
    b = PaperBroker(settings(), persist=False)
    b.open("long", 100.0, 0, "t")
    t = b.check_stops(candle_low=85, candle_high=91, candle_open=90, when=1)
    assert t["price"] == pytest.approx(90)  # worse than the 92 stop


def test_old_long_only_state_file_still_loads(tmp_path):
    s = settings(tmp_path)
    with open(s.state_file, "w") as f:
        json.dump({"cash": 7500, "coins": 1.5, "entry_price": 100, "cost_basis": 150}, f)
    a = PaperBroker(s).account
    assert a.side == "long" and a.coins == 1.5


# --- engine: what happens each day --------------------------------------------

def test_engine_flips_long_to_short():
    s = settings()
    b = PaperBroker(s, persist=False)
    c = candles_from([10, 10, 10, 10, 10, 12])
    on_new_candle(b, c, s)
    assert b.account.side == "long"
    c = candles_from([10, 10, 10, 10, 10, 12, 9])
    out = on_new_candle(b, c, s)
    assert [t["side"] for t in out["trades"]] == ["SELL", "SHORT"]
    assert b.account.side == "short"


def test_engine_waits_for_flip_after_stop():
    s = settings()
    b = PaperBroker(s, persist=False)
    on_new_candle(b, candles_from([10, 10, 10, 10, 10, 12]), s)
    # next day crashes through the 8% stop but bias is still UP at the close
    c = candles_from([10, 10, 10, 10, 10, 12, 12.5])
    c[-1] = Candle(c[-1].time, 12, 12.6, 10.5, 12.5, 1)
    out = on_new_candle(b, c, s)
    assert out["trades"][0]["side"] == "SELL" and b.account.side == ""
    assert "waiting" in out["note"]
    # bias flips down -> trades again (short)
    on_new_candle(b, candles_from([10, 10, 10, 10, 10, 12, 12.5, 8]), s)
    assert b.account.side == "short"


def test_claude_veto_keeps_bot_flat():
    s = settings()
    b = PaperBroker(s, persist=False)
    out = on_new_candle(b, candles_from([10, 10, 10, 10, 10, 12]), s, approve=lambda sig, side: (False, {"note": "no"}))
    assert b.account.side == "" and out["note"] == "no"


# --- backtest -----------------------------------------------------------------

def test_backtest_runs_long_and_short():
    import math
    closes = [100 + 20 * math.sin(i / 15) for i in range(400)]
    r = run_backtest(candles_from(closes), settings(bias_ma=10))
    sides = {t["side"] for t in r["trades"]}
    assert {"BUY", "SELL", "SHORT", "COVER"} <= sides
    assert r["time_long_pct"] + r["time_short_pct"] > 90
    assert r["final_equity"] > 0


def test_resample_to_4h():
    hourly = [Candle(i * 3600, i, i + 0.5, i - 0.5, i + 0.2, 1) for i in range(9)]
    four = resample(hourly, 240)
    assert len(four) == 2
    assert (four[0].open, four[0].high, four[0].low, four[0].close, four[0].volume) == (0, 3.5, -0.5, 3.2, 4)


# --- live loop ----------------------------------------------------------------

UP_CANDLES = candles_from([10, 10, 10, 10, 10, 10, 12])


@pytest.fixture
def live(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "LAST_CANDLE_FILE", str(tmp_path / "last.json"))
    monkeypatch.setattr(bot, "ACTIVITY_FILE", str(tmp_path / "activity.jsonl"))
    monkeypatch.setattr(bot, "EQUITY_FILE", str(tmp_path / "equity.csv"))
    monkeypatch.setattr(bot, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(bot, "fetch_candles", lambda pair, m: UP_CANDLES)
    s = settings(tmp_path)
    return s, PaperBroker(s)


def test_live_step_opens_once_per_candle(live):
    s, b = live
    bot.step(s, b)
    assert b.account.side == "long"
    coins = b.account.coins
    bot.step(s, b)  # same candle again: must not act twice
    assert b.account.coins == coins


def test_live_step_retries_candle_after_crash(live):
    s, b = live
    real_open = b.open
    b.open = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("network died"))
    with pytest.raises(RuntimeError):
        bot.step(s, b)
    assert not bot._already_processed(UP_CANDLES[-1].time)
    b.open = real_open
    bot.step(s, b)
    assert b.account.side == "long"
    assert bot._already_processed(UP_CANDLES[-1].time)


def test_activity_and_equity_logged(live):
    s, b = live
    bot.step(s, b)
    e = [json.loads(line) for line in open(bot.ACTIVITY_FILE)][-1]
    assert (e["bias"], e["signal"], e["action"], e["position"]) == ("UP", "LONG", "BUY", "long")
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


def test_claude_approves_long(live, monkeypatch):
    sent = _fake_claude(monkeypatch, {"approve": True, "confidence": 0.8, "reasoning": "ok"})
    s, b = _ai_live(live)
    bot.step(s, b)
    assert b.account.side == "long"
    body = sent["body"]
    assert body["model"] == "claude-opus-5-5"
    assert "open a LONG" in body["messages"][0]["content"]
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in sent["headers"]["anthropic-beta"]


@pytest.mark.parametrize("reply", [
    {"approve": False, "confidence": 0.9, "reasoning": "no"},   # veto
    {"approve": True, "confidence": 0.3, "reasoning": "meh"},   # too unsure
])
def test_claude_veto_or_low_confidence_skip(live, monkeypatch, reply):
    s, b = _ai_live(live)
    _fake_claude(monkeypatch, reply)
    bot.step(s, b)
    assert b.account.side == ""


@pytest.mark.parametrize("kwargs", [
    {"status": 500},                       # Claude API down
    {"text": "not json at all"},           # garbled reply
    {"reply": {"approve": True}},          # missing fields
    {"reply": {"approve": True, "confidence": 1, "reasoning": "x"}, "stop_reason": "refusal"},
])
def test_claude_problems_never_open_a_position(live, monkeypatch, kwargs):
    s, b = _ai_live(live)
    _fake_claude(monkeypatch, **kwargs)
    bot.step(s, b)  # must not crash
    assert b.account.side == ""


# --- status page ----------------------------------------------------------------

def test_status_page_written(live, monkeypatch, tmp_path):
    import trading_bot.report as report
    s, b = live
    bot.step(s, b)  # opens a long
    monkeypatch.setattr(report, "STATUS_FILE", str(tmp_path / "STATUS.md"))
    monkeypatch.setattr(report, "STATUS_DIR", str(tmp_path / "status"))
    text = report.write_report(s, bot.ACTIVITY_FILE, bot.EQUITY_FILE, candles=UP_CANDLES + [UP_CANDLES[-1]])
    assert "LONG" in text and "Account value" in text and "Open long" in text
    assert (tmp_path / "status" / "price.svg").read_text().startswith("<svg")
    assert (tmp_path / "status" / "equity.svg").read_text().startswith("<svg")


# --- FVG scalping -----------------------------------------------------------------

def _c(t, o, h, l, c):
    return Candle(t * 900, o, h, l, c, 1)


def _short_setup():
    # C0 low 101 is above C2 high 99 -> real FVG around the red C1 (102 -> 94)
    # C2 green, high 99 reaches past C1's 50% (98); C3 closes 97 < C2 high 99
    return [_c(0, 103, 104, 101, 101.5), _c(1, 101.5, 102, 94, 94.5),
            _c(2, 95, 99, 94.8, 98.5), _c(3, 98.5, 98.8, 96.8, 97)]


def _mirror(cs):
    return [_c(x.time // 900, 200 - x.open, 200 - x.low, 200 - x.high, 200 - x.close) for x in cs]


def test_short_setup_matches_the_drawing():
    from trading_bot.scalp import find_setup
    st = find_setup(_short_setup(), 3, "DOWN", settings())
    assert st.side == "short" and st.entry == 97
    assert st.stop == 102                                  # C1's high
    assert st.breakeven_at == 94                           # C1's low
    assert st.target == pytest.approx(97 - 1.5 * 5)        # 1.5R


def test_short_setup_rules_each_matter():
    from trading_bot.scalp import find_setup
    s, c = settings(), _short_setup()
    assert find_setup(c, 3, "UP", s) is None                                   # wrong daily bias
    no_gap = list(c); no_gap[0] = _c(0, 103, 104, 98.5, 99)                    # C0 low below C2 high
    assert find_setup(no_gap, 3, "DOWN", s) is None
    shallow = list(c); shallow[2] = _c(2, 95, 97.5, 94.8, 97)                  # C2 only reaches 44%
    assert find_setup(shallow, 3, "DOWN", s) is None
    red_c2 = list(c); red_c2[2] = _c(2, 98.5, 99, 94.8, 95)                    # C2 red
    assert find_setup(red_c2, 3, "DOWN", s) is None
    closes_above = list(c); closes_above[3] = _c(3, 98.5, 100, 98, 99.5)       # C3 closes above C2 high
    assert find_setup(closes_above, 3, "DOWN", s) is None


def test_long_setup_is_the_mirror():
    from trading_bot.scalp import find_setup
    st = find_setup(_mirror(_short_setup()), 3, "UP", settings())
    assert st.side == "long" and st.entry == 103 and st.stop == 98 and st.breakeven_at == 106
    assert st.target == pytest.approx(103 + 1.5 * 5)


def test_risk_sizing_loses_1pct_at_stop():
    from trading_bot.scalp import position_notional
    s = settings(fee_pct=0)
    assert position_notional(10_000, 100, 98, s) == pytest.approx(5_000)      # 2% stop
    assert position_notional(10_000, 100, 99.9, s) == pytest.approx(10_000)   # capped, no leverage


def _daily_down():
    return [Candle(d * 86400 - 3 * 86400, 0, 0, 0, px, 0) for d, px in enumerate([110, 105, 100])]


def test_scalp_take_profit():
    from trading_bot.scalp import run_scalp_backtest
    c = _short_setup() + [_c(4, 97, 97.5, 89, 89.2)]
    r = run_scalp_backtest(c, _daily_down(), settings(bias_ma=2))
    assert [t["side"] for t in r["trades"]] == ["SHORT", "COVER"]
    assert "Take-profit" in r["trades"][1]["reason"] and r["trades"][1]["pnl"] > 0


def test_scalp_break_even_then_stopped_at_entry():
    from trading_bot.scalp import run_scalp_backtest
    s = settings(bias_ma=2, fee_pct=0)
    c = _short_setup() + [_c(4, 97, 97.2, 93.9, 95),     # touches C1 low 94 -> stop to 97
                          _c(5, 95, 97.5, 94.5, 97.3)]   # back up to 97 -> out at break-even
    r = run_scalp_backtest(c, _daily_down(), s)
    exit_ = r["trades"][1]
    assert exit_["side"] == "COVER" and exit_["price"] == pytest.approx(97)
    assert exit_["pnl"] == pytest.approx(0, abs=0.01)


def test_scalp_stop_loss_before_break_even():
    from trading_bot.scalp import run_scalp_backtest
    s = settings(bias_ma=2, fee_pct=0)
    c = _short_setup() + [_c(4, 97, 102.5, 96, 101)]     # straight up through C1 high
    r = run_scalp_backtest(c, _daily_down(), s)
    exit_ = r["trades"][1]
    assert exit_["price"] == pytest.approx(102)
    assert exit_["pnl"] == pytest.approx(-0.01 * s.starting_cash, rel=0.01)   # lost 1%


def test_leveraged_short_risks_exactly_1pct():
    from trading_bot.scalp import run_scalp_backtest
    s = settings(bias_ma=2, fee_pct=0, scalp_max_notional_pct=20.0)
    # stop 0.5% away: 1% risk needs a position of 2x the account
    c = [_c(0, 1006, 1007, 1005, 1005.5), _c(1, 1005.5, 1005.5, 995, 995.5),
         _c(2, 995.5, 1001, 995.2, 1000.5), _c(3, 1000.5, 1000.8, 1000, 1000.47)]
    c += [_c(4, 1000.5, 1006, 1000, 1005.8)]
    r = run_scalp_backtest(c, _daily_down(), s)
    assert r["trades"][0]["side"] == "SHORT"
    assert r["trades"][1]["pnl"] == pytest.approx(-0.01 * s.starting_cash, rel=0.02)
