"""Snapshot JSON dello stato di analisi a un istante T (solo candele chiuse a T).

Uso:
  python -m engine.pipeline --csv data/EURUSD_5m.csv --feed dukascopy_csv --symbol EURUSD
  python -m engine.pipeline --csv ... --feed ... --symbol ... --at 2025-03-14T14:35:00Z --calendar data/cal.csv
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone

import numpy as np

from normalizers.calendar import CalendarFeed
from normalizers.quality import in_quiet_hours, missing_last_day, quiet_intervals
from normalizers.sessions import DAY, market_closed, ny_wall_ns, session_name
from .briefing import briefing
from .context import Context
from .dealing_range import position, range_at, zone_of
from .fvg import fill_pct
from .kill_switch import SPREAD_BLOCK, SPREAD_NA
from .news_filter import news_state
from .strategies import Setup, generate_all
from .strategies.strategy_d import doji_context
from .tfdata import iso, tf_ns, to_ns

SCHEMA_VERSION = "1.5"   # 1.2: formed_at e blocco "live"; 1.3: news.upcoming; 1.4: briefing (sintesi a frasi fisse)
                         # 1.5: blocco "instrument" (classe, valute delle news, spread normale, pause abituali)
TREND = {1: "BULL", -1: "BEAR", 0: "NON_DEFINITO"}
HTF = ("1D", "4H", "1H")


def _digits(instrument: dict) -> int:
    p = instrument.get("point")
    return int(round(-math.log10(p))) if p else 6


def snapshot(ctx: Context, t: int | None = None, calendar: CalendarFeed | None = None, now: int | None = None,
             setups: list[Setup] | None = None, check_news_age: bool = True, live: bool = False,
             source_error: str | None = None) -> dict:
    """`live=True`: `now` è l'orologio reale e un feed fermo a mercato aperto blocca il verdetto.
    `source_error`: la fonte non risponde più (es. terminale chiuso): il contesto è l'ultimo ricevuto
    e il verdetto è sempre NO_TRADE con FONTE_IN_ERRORE."""
    base, cfg = ctx.base, ctx.cfg
    j = len(base) - 1 if t is None else base.idx_asof(int(t))
    if j < 0:
        raise ValueError("Nessuna candela base chiusa all'istante richiesto")
    T = int(base.ct[j])
    nd = _digits(ctx.instrument)
    px = lambda x: None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), nd)
    price = float(base.c[j])
    setups = generate_all(ctx) if setups is None else setups

    # --- qualità dati e stato del mercato
    bars_day = DAY // tf_ns(base.tf)
    missing = missing_last_day(ctx.missing_cum, j, bars_day)
    missing_tf = [tf for tf, d in ctx.tfs.items() if d.idx_asof(T) < 0 or np.isnan(d.atr[d.idx_asof(T)])]
    data_ok = missing <= cfg["kill_switch"]["max_missing_bars_day"] and not missing_tf
    quality = {"status": "OK" if data_ok else "DEGRADATO", "missing_bars_last_day": missing,
               "missing_tf": missing_tf, **{k: v for k, v in ctx.quality.items()}}
    kill_reasons = ctx.kill.reasons(j)
    sess, overlap = session_name(T, cfg["sessions"])
    sp_state = int(ctx.kill.spread[j])
    market = {
        "session": sess, "overlap": overlap, "market_open": not bool(ctx.kill.closed[j]),
        "spread": px(base.spread[j]), "spread_typical": ctx.instrument.get("spread_typical"),
        "spread_check": "NON_DISPONIBILE" if sp_state == SPREAD_NA else "BLOCCO" if sp_state == SPREAD_BLOCK else "OK",
        "gap_check": "BLOCCO" if ctx.kill.gap[j] else "OK",
        "kill_switch": bool(kill_reasons), "kill_reasons": kill_reasons,
    }

    # --- freschezza del feed (solo in live): candele ferme a mercato aperto = non si decide nulla
    live_out, feed_stale = None, False
    if live:
        if now is None:
            raise ValueError("live=True richiede l'orologio `now`")
        age_s = int((int(now) - T) // 1_000_000_000)
        open_now = not bool(market_closed(ny_wall_ns(int(now)))[0])
        limit_s = int(cfg["live"]["stale_after_candles"]) * tf_ns(base.tf) // 1_000_000_000
        # nella pausa propria dello strumento (es. indici prima del rollover) candele ferme = mercato chiuso, non feed rotto
        if open_now and age_s > limit_s and bool(in_quiet_hours(int(now), ctx.instrument.get("quiet_hours_ny"))[0]):
            open_now = False
        feed_stale = open_now and age_s > limit_s
        live_out = {"now": iso(now), "last_close_age_s": age_s, "stale_after_s": limit_s,
                    "market_open_now": open_now, "feed_stale": feed_stale, "source_error": source_error}
        # Mercato chiuso adesso ma ultima candela presa a mercato aperto (fine settimana dopo una
        # chiusura anticipata, orari del broker più corti): conta l'orologio reale, non la candela.
        if not open_now and "MERCATO_CHIUSO" not in kill_reasons:
            kill_reasons = ["MERCATO_CHIUSO", *kill_reasons]
            market.update(market_open=False, kill_switch=True, kill_reasons=kill_reasons)

    # --- news
    news = news_state(calendar, T, ctx.instrument.get("currencies", []), cfg["news"],
                      now=now if now is not None else T, check_age=check_news_age)
    news_ok = news["status"] == "VERIFICATO_OK"

    # --- contesto HTF
    dr_cfg = cfg["dealing_range"]
    htf, events = {}, []
    for tf in HTF:
        d, st = ctx.tfs[tf], ctx.structure[tf]
        k = d.idx_asof(T)
        last = st.last_event(T)
        htf[tf] = {"trend": TREND[int(st.trend[k])] if k >= 0 else TREND[0],
                   "atr": px(d.atr[k]) if k >= 0 else None, "last_event_id": last.id if last else None}
    # giornate già chiuse a T su cui poggia il trend 1D: con poca storia il trend dipende dalla finestra caricata
    htf["1D"]["history_days"] = int(ctx.daily_extra_days + max(ctx.tfs["1D"].idx_asof(T) + 1, 0))
    rng = range_at(ctx.tfs[dr_cfg["tf"]], ctx.structure[dr_cfg["tf"]], T, dr_cfg)
    htf[dr_cfg["tf"]]["dealing_range"] = None if rng is None else {
        "high": px(rng["high"]), "low": px(rng["low"]), "eq": px(rng["eq"]),
        "position_pct": round(100 * position(rng, price), 1), "zone": zone_of(rng, price, dr_cfg),
        "valid": rng["valid"]}
    for tf in ("1D", "4H", "1H", "15m", "5m"):
        st = ctx.structure[tf]
        hi = int(np.searchsorted(st.conf_times, T, "right"))
        for e in st.events[max(hi - 3, 0):hi]:
            events.append({"id": e.id, "tf": tf, "type": e.type, "direction": e.direction, "price": px(e.price),
                           "origin_price": px(e.origin_price), "displacement": e.displacement,
                           "confirmed_at": iso(e.confirmed_at)})

    # --- livelli e zone (i più vicini al prezzo)
    near = lambda items, key, n: sorted(items, key=lambda x: abs(key(x) - price))[:n]
    lt = ctx.level_table
    liq = [{"id": lv.id, "type": lv.type, "tf": lv.tf, "side": lv.side, "price": px(lv.price),
            "status": lv.status(T), "formed_at": iso(lv.formed_at), "confirmed_at": iso(lv.confirmed_at)}
           for lv in near([lt.levels[i] for i in np.flatnonzero(lt.active(T))], lambda lv: lv.price, 14)]
    fvgs = []
    for tf in ("15m", "1H", "4H"):
        for f in ctx.fvgs[tf]:
            if f.confirmed_at <= T and f.status(T) != "INVALIDATO":
                fvgs.append(f)
    fvg_out = [{"id": f.id, "tf": f.tf, "direction": f.direction, "top": px(f.top), "bottom": px(f.bottom),
                "ce": px(f.ce), "fill_pct": fill_pct(f, base, T), "status": f.status(T),
                "across_gap": f.across_gap, "formed_at": iso(f.ts), "confirmed_at": iso(f.confirmed_at)}
               for f in near(fvgs, lambda f: f.ce, 12)]
    obs = [ob for tf in cfg["order_block"]["tfs"] for ob in ctx.obs.get(tf, ())
           if ob.confirmed_at <= T and ob.status(T) != "INVALIDATO"]
    ob_out = [{"id": ob.id, "tf": ob.tf, "direction": ob.direction, "top": px(ob.top), "bottom": px(ob.bottom),
               "status": ob.status(T), "event_id": ob.event_id, "fvg_ids": list(ob.fvg_ids),
               "confluence_ob_fvg": bool(ob.confluence_at <= T),
               "pd_zone": zone_of(rng, (ob.top + ob.bottom) / 2, dr_cfg) if rng else None,
               "formed_at": iso(ob.ts), "confirmed_at": iso(ob.confirmed_at)}
              for ob in near(obs, lambda ob: (ob.top + ob.bottom) / 2, 8)]
    doji_out = []
    for tf in cfg["doji"]["tfs"]:
        for dj in ctx.dojis.get(tf, ()):
            if T - 6 * tf_ns(tf) < dj.confirmed_at <= T:
                direction, refs = doji_context(ctx, dj)
                doji_out.append({"id": dj.id, "tf": tf, "kind": dj.kind, "body_ratio": dj.body_ratio,
                                 "high": px(dj.high), "low": px(dj.low), "cluster": dj.cluster,
                                 "contextual": direction is not None, "direction": direction, "level_ids": refs,
                                 "confirmed_at": iso(dj.confirmed_at)})

    # --- setup e verdetto
    gate_reasons = []
    if not news_ok:
        gate_reasons.append("NEWS_" + news["status"])
    gate_reasons += kill_reasons
    # strumento preso dal catalogo del terminale: senza uno spread di riferimento il controllo non c'è, quindi si blocca
    if live and sp_state == SPREAD_NA and ctx.instrument.get("spread_required"):
        gate_reasons.append("SPREAD_NON_VERIFICABILE")
    if not data_ok:
        gate_reasons.append("DATI_DEGRADATI")
    if feed_stale:
        gate_reasons.append("FEED_FERMO")
    if source_error:
        gate_reasons.append("FONTE_IN_ERRORE")
    setup_out = []
    for s in setups:
        st = s.state_at(T)
        if st is None:
            continue
        confirmed = st == "CONFERMATO"
        checklist = [{"rule": r, "ok": True, "ref": ref} for r, ref in s.pre_rules]
        checklist.append({"rule": s.confirm_rule, "ok": confirmed, "ref": s.confirm_ref if confirmed else None})
        reasons = []
        if not confirmed:
            reasons.append("CONFERMA_LTF_ASSENTE")
        else:
            checklist.append({"rule": "rr_minimo", "ok": s.rr_ok, "ref": s.target_ref})
            if not s.rr_ok:
                reasons.append(s.reject_reason or "RR_INSUFFICIENTE")
        checklist += [{"rule": "news_ok", "ok": news_ok, "ref": None},
                      {"rule": "kill_switch_off", "ok": not kill_reasons, "ref": None},
                      {"rule": "dati_ok", "ok": data_ok, "ref": None}]
        reasons += gate_reasons
        state = "IN_ATTESA" if not confirmed else "VALIDO" if not reasons else "NO_TRADE"
        setup_out.append({
            "id": s.id, "strategy": s.strategy, "direction": s.direction, "state": state, "poi_ids": s.poi_ids,
            "checklist": checklist,
            "entry": px(s.entry) if confirmed else None, "stop": px(s.stop) if confirmed else None,
            "target": px(s.target) if confirmed else None, "rr": s.rr if confirmed else None,
            "armed_at": iso(s.armed_at), "expires_at": iso(s.expires_at), "blocking_reasons": reasons})
    if any(s["state"] == "VALIDO" for s in setup_out):
        verdict = {"state": "VALIDO", "reasons": []}
    elif gate_reasons:
        verdict = {"state": "NO_TRADE", "reasons": gate_reasons}
    elif any(s["state"] == "IN_ATTESA" for s in setup_out):
        verdict = {"state": "IN_ATTESA", "reasons": ["CONFERMA_LTF_ASSENTE"]}
    else:
        verdict = {"state": "NO_TRADE", "reasons": ["NESSUN_SETUP"]}

    feed = dict(ctx.feed)
    feed["last_candle_close"] = iso(T)
    out = {
        "schema_version": SCHEMA_VERSION, "symbol": ctx.symbol,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "as_of": {"tf": base.tf, "close_time": iso(T), "price": px(price)},
        "instrument": {"type": ctx.instrument.get("type"), "description": ctx.instrument.get("description"),
                       "news_currencies": list(ctx.instrument.get("currencies", [])),
                       "spread_typical": ctx.instrument.get("spread_typical"),
                       "spread_source": ctx.instrument.get("spread_source", "IMPOSTATO" if ctx.instrument.get("spread_typical") else None),
                       "quiet_hours_ny": quiet_intervals(ctx.instrument.get("quiet_hours_ny"))},
        "data_source": feed, "data_quality": quality, "market_state": market, "live": live_out,
        "news_status": news["status"], "news": news, "htf": htf, "events": events,
        "levels": {"liquidity": liq, "fvg": fvg_out, "order_blocks": ob_out, "doji": doji_out},
        "setups": setup_out, "verdict": verdict,
    }
    out["briefing"] = briefing(out, nd, cfg.get("ui", {}).get("timezone", "Europe/Rome"))
    return out


def main() -> None:
    from connectors.calendar import load_calendar
    from connectors.loader import load_candles
    from .context import build_context

    ap = argparse.ArgumentParser(description="Snapshot JSON di analisi")
    ap.add_argument("--csv", required=True)
    ap.add_argument("--feed", default="dukascopy_csv")
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--at", default=None, help="istante UTC (ISO); default: ultima candela")
    ap.add_argument("--calendar", default=None)
    args = ap.parse_args()
    df, meta, instrument, report = load_candles(args.csv, args.feed, args.symbol)
    ctx = build_context(df, args.symbol, instrument=instrument, feed=meta, quality=report)
    cal = load_calendar(args.calendar) if args.calendar else None
    out = snapshot(ctx, to_ns(args.at) if args.at else None, cal)
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
