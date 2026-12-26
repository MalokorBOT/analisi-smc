"""Test di fill, backtest end-to-end e assenza di lookahead."""
from __future__ import annotations

import json

import numpy as np

from backtest.fills import simulate
from backtest.runner import run
from engine.config import load_config, load_instruments
from engine.context import build_context, truncate
from engine.pipeline import snapshot
from engine.strategies import generate_all
from engine.tfdata import NEVER
from tests.helpers import make_tf, synth_5m

_CACHE: dict = {}


def _full():
    if not _CACHE:
        df = synth_5m(days=40)
        cfg = load_config()
        inst = load_instruments()["EURUSD"]
        ctx = build_context(df, "EURUSD", cfg, inst, {"feed_id": "synthetic"})
        _CACHE.update(df=df, cfg=cfg, inst=inst, ctx=ctx, setups=generate_all(ctx))
    return _CACHE


def test_fills_conservative_rules():
    sp = np.full(3, 0.1)
    both = make_tf([(100, 100, 100, 100), (100, 102.5, 98.5, 101), (101, 101, 101, 101)], tf="5m")
    f = simulate(both, sp, 0, "LONG", 100.0, 99.0, 102.0, 10)
    assert f.outcome == "SL" and abs(f.r - (-1.1)) < 1e-9          # stop e target nella stessa candela -> stop

    tp = make_tf([(100, 100, 100, 100), (100, 102.5, 99.5, 102), (102, 102, 102, 102)], tf="5m")
    f = simulate(tp, sp, 0, "LONG", 100.0, 99.0, 102.0, 10)
    assert f.outcome == "TP" and abs(f.r - 1.9) < 1e-9             # lo spread riduce il guadagno

    gap = make_tf([(100, 100, 100, 100), (98.5, 98.8, 98.2, 98.6), (98.6, 98.6, 98.6, 98.6)], tf="5m")
    f = simulate(gap, sp, 0, "LONG", 100.0, 99.0, 102.0, 10)
    assert f.outcome == "SL_GAP" and abs(f.r - (-1.6)) < 1e-9      # apertura oltre lo stop

    short = make_tf([(100, 100, 100, 100), (100, 100.95, 99.5, 100.2), (100.2, 100.2, 100.2, 100.2)], tf="5m")
    f = simulate(short, sp, 0, "SHORT", 100.0, 101.0, 98.0, 10)
    assert f.outcome == "SL" and abs(f.r - (-1.0)) < 1e-9          # lo short esce in ask: 100.95 + 0.1 >= 101

    flat = make_tf([(100, 100, 100, 100)] * 3, tf="5m")
    assert simulate(flat, sp, 0, "LONG", 100.0, 99.0, 102.0, 10).outcome == "OPEN"
    assert simulate(flat, sp, 0, "LONG", 100.0, 99.0, 102.0, 2).outcome == "TIMEOUT"


def test_backtest_runs_and_news_gate():
    c = _full()
    trades, summary = run(c["ctx"], None, "ignore")
    assert summary["news_filter"] == "NON_APPLICATO" and len(trades) > 0
    done = trades[trades["outcome"].isin(["TP", "SL", "SL_GAP", "TIMEOUT"])]
    assert len(done) > 0 and np.isfinite(done["r"]).all()
    assert (done.loc[done["outcome"] == "SL", "r"] <= -1.0 + 1e-9).all()

    blocked, summary2 = run(c["ctx"], None, "enforce")           # senza calendario: nessun trade
    assert (blocked["outcome"] == "SKIP").all() and (blocked["skip_reason"] == "NEWS_DATI_ASSENTI").all()
    assert summary2["strategies"] == {}


def test_setup_invariants():
    for s in _full()["setups"]:
        assert s.armed_at < s.expires_at
        if s.cancelled_at != NEVER:
            assert s.confirmed_at == NEVER and s.cancel_reason
        if s.rr_ok:
            assert s.confirmed_at != NEVER and s.armed_at <= s.confirmed_at <= s.expires_at
            sign = 1 if s.direction == "LONG" else -1
            assert (s.entry - s.stop) * sign > 0 and (s.target - s.entry) * sign > 0
            assert s.rr >= (1.0 if s.strategy == "D" else 2.0)


def test_no_lookahead():
    """Lo snapshot a T calcolato su tutti i dati deve coincidere con quello calcolato solo sui dati fino a T."""
    c = _full()
    base = c["ctx"].base
    times = [int(base.ct[i]) for i in np.linspace(len(base) * 0.5, len(base) - 2, 5).astype(int)]
    for strat in ("A", "B", "D"):                                 # istanti in cui un setup è visibile
        ss = [s for s in c["setups"] if s.strategy == strat and s.armed_at > base.ct[len(base) // 2]]
        times += [s.armed_at for s in ss[:2]] + [s.confirmed_at for s in ss if s.confirmed_at != NEVER][:2]
    checked_setups = 0
    for t in sorted(set(times)):
        part = build_context(truncate(c["df"], t, "5m"), "EURUSD", c["cfg"], c["inst"], {"feed_id": "synthetic"})
        a = snapshot(c["ctx"], t, setups=c["setups"])
        b = snapshot(part, t)
        a.pop("generated_at"), b.pop("generated_at")
        assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True), f"lookahead a t={t}"
        checked_setups += len(a["setups"])
    assert checked_setups > 0
