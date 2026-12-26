"""Backtest: dai setup confermati ai trade simulati.

I setup portano tempi espliciti (innesco, conferma) calcolati solo su candele già chiuse,
quindi il replay non può guardare avanti. Qui si applicano i filtri globali all'istante
di ingresso (news, kill-switch, qualità dati) e si simula l'esito candela per candela.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.context import Context
from engine.news_filter import STATUS, news_codes
from engine.strategies import generate_all
from engine.tfdata import iso, tf_ns
from normalizers.calendar import CalendarFeed
from normalizers.quality import missing_last_day
from normalizers.sessions import DAY, session_codes
from .fills import simulate, spread_series
from .metrics import report

COLUMNS = ["id", "strategy", "direction", "entry_time", "exit_time", "entry", "stop", "target", "rr_planned",
           "outcome", "r", "hold_candles", "session", "news_status", "sample", "skip_reason", "poi"]


def run(ctx: Context, calendar: CalendarFeed | None = None, news_mode: str = "enforce") -> tuple[pd.DataFrame, dict]:
    """news_mode: "enforce" applica il filtro news (senza calendario nessun trade passa);
    "ignore" lo disattiva in modo esplicito e lo dichiara nel report."""
    if news_mode not in ("enforce", "ignore"):
        raise ValueError("news_mode deve essere 'enforce' o 'ignore'")
    base, cfg = ctx.base, ctx.cfg
    bt = cfg["backtest"]
    setups = generate_all(ctx)
    cands = sorted((s for s in setups if s.entry_idx >= 0 and s.rr_ok), key=lambda s: (s.confirmed_at, s.id))

    idx = np.array([s.entry_idx for s in cands], dtype="int64")
    times = base.ct[idx] if idx.size else np.array([], dtype="int64")
    codes = news_codes(calendar, times, ctx.instrument.get("currencies", []), cfg["news"])
    sessions = session_codes(times, cfg["sessions"]) if idx.size else []
    kill = ctx.kill.blocked()
    cost = ctx.instrument.get("spread_backtest", ctx.instrument.get("spread_typical"))    # ipotesi di costo, non lo spread live
    sp = spread_series(base, cost)
    bars_day = DAY // tf_ns(base.tf)
    span = int(base.ct[-1] - base.ts[0]) if len(base) else 0
    split_t = int(base.ts[0] + bt["is_fraction"] * span) if len(base) else 0

    rows, busy = [], {}
    for n_, s in enumerate(cands):
        i, t = int(idx[n_]), int(times[n_])
        row = {"id": s.id, "strategy": s.strategy, "direction": s.direction, "entry_time": iso(t),
               "exit_time": None, "entry": s.entry, "stop": s.stop, "target": s.target, "rr_planned": s.rr,
               "outcome": "SKIP", "r": np.nan, "hold_candles": 0, "session": sessions[n_],
               "news_status": STATUS[int(codes[n_])] if news_mode == "enforce" else "NON_APPLICATO",
               "sample": "IS" if t < split_t else "OOS", "skip_reason": None,
               "poi": ";".join(str(p) for p in s.poi_ids)}
        if news_mode == "enforce" and codes[n_] != 0:
            row["skip_reason"] = "NEWS_" + STATUS[int(codes[n_])]
        elif kill[i]:
            row["skip_reason"] = "KILL_" + "+".join(ctx.kill.reasons(i))
        elif missing_last_day(ctx.missing_cum, i, bars_day) > cfg["kill_switch"]["max_missing_bars_day"]:
            row["skip_reason"] = "DATI_DEGRADATI"
        elif bt["one_trade_per_strategy"] and t < busy.get(s.strategy, 0):
            row["skip_reason"] = "POSIZIONE_APERTA"
        else:
            f = simulate(base, sp, i, s.direction, s.entry, s.stop, s.target, int(bt["max_hold_candles"]))
            row.update({"outcome": f.outcome, "r": f.r, "hold_candles": f.exit_idx - i,
                        "exit_time": iso(int(base.ct[f.exit_idx])) if f.outcome != "OPEN" else None})
            busy[s.strategy] = int(base.ct[f.exit_idx])
        rows.append(row)

    trades = pd.DataFrame(rows, columns=COLUMNS)
    funnel = {}
    for name in sorted({s.strategy for s in setups}):
        ss = [s for s in setups if s.strategy == name]
        tr = trades[trades["strategy"] == name]
        funnel[name] = {
            "setup_innescati": len(ss),
            "annullati": sum(s.cancel_reason is not None for s in ss),
            "confermati_ltf": sum(s.entry_idx >= 0 for s in ss),
            "scartati_rr_o_stop": sum(s.entry_idx >= 0 and not s.rr_ok for s in ss),
            "scartati_filtri": {k: int(v) for k, v in tr["skip_reason"].dropna().value_counts().items()},
            "trade_eseguiti": int((tr["outcome"] != "SKIP").sum()),
        }
    summary = {
        "symbol": ctx.symbol, "feed": ctx.feed.get("feed_id"),
        "period": {"from": iso(int(base.ts[0])), "to": iso(int(base.ct[-1])), "split_is_oos": iso(split_t)},
        "candles_base": len(base),
        "news_filter": "APPLICATO" if news_mode == "enforce" else "NON_APPLICATO",
        "spread": "dal feed" if not np.isnan(base.spread).all() else f"ipotesi {cost}",
        "funnel": funnel, "strategies": report(trades),
    }
    return trades, summary
