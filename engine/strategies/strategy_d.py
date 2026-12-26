"""Strategia D: Doji contestualizzata su livello chiave, R:R fisso.

  1. doji (15m o 1H) non in cluster
  2. contesto: la doji tocca un livello attivo e mai violato prima (liquidità o OB) e il corpo
     resta dal lato giusto:
       resistenza: H >= livello - tol  e  max(O,C) <= livello   -> SHORT (GRAVESTONE o LONG_LEGGED)
       supporto:   L <= livello + tol  e  min(O,C) >= livello   -> LONG  (DRAGONFLY o LONG_LEGGED)
     Se tocca sia una resistenza sia un supporto, è ambigua e si scarta.
  3. conferma: entro `confirm_window` candele 5m, chiusura oltre l'estremo della doji opposto
     al livello, senza prima una chiusura oltre l'altro estremo
  4. ingresso alla chiusura di conferma; stop oltre l'estremo della doji + buffer; target = rr * rischio
"""
from __future__ import annotations

import numpy as np

from ..context import Context
from ..doji import Doji
from ..tfdata import tf_ns
from .base import Setup

NAME = "D"


class _ObTable:
    def __init__(self, ctx: Context):
        obs = [ob for tf in ctx.cfg["order_block"]["tfs"] for ob in ctx.obs.get(tf, ())]
        self.obs = obs
        f = lambda attr, dt: np.array([getattr(o, attr) for o in obs], dtype=dt)
        self.top, self.bottom = f("top", "float64"), f("bottom", "float64")
        self.sign = np.array([1 if o.direction == "BULL" else -1 for o in obs], dtype="int8")
        self.conf, self.touched, self.inval = f("confirmed_at", "int64"), f("touched_at", "int64"), f("invalidated_at", "int64")


def _ob_table(ctx: Context) -> _ObTable:
    if not hasattr(ctx, "_ob_table"):
        ctx._ob_table = _ObTable(ctx)
    return ctx._ob_table


def _allowed(ctx: Context) -> tuple[np.ndarray, bool]:
    """Filtro opzionale sui livelli ammessi (strategies.D.allowed_levels).

    Token: tipo del livello ("PDH", "ASIA_H"), tipo con timeframe ("EQH:1H") oppure "OB".
    None = tutti i livelli.
    """
    allowed = ctx.cfg["strategies"][NAME].get("allowed_levels")
    key = None if allowed is None else tuple(allowed)
    cache = ctx.__dict__.setdefault("_d_allowed", {})
    if key not in cache:
        lt = ctx.level_table
        if key is None:
            cache[key] = (np.ones(len(lt.levels), dtype=bool), True)
        else:
            ok = np.array([lv.type in key or f"{lv.type}:{lv.tf}" in key for lv in lt.levels], dtype=bool)
            cache[key] = (ok, "OB" in key)
    return cache[key]


def doji_context(ctx: Context, dj: Doji) -> tuple[str | None, list[str]]:
    """(direzione, id dei livelli) se la doji è contestualizzata, altrimenti (None, [])."""
    if dj.cluster:
        return None, []
    cfg = ctx.cfg["doji"]
    a = ctx.tfs[dj.tf].atr[dj.idx]
    tol = cfg["level_tol_atr"] * a
    hi_body, lo_body = max(dj.open, dj.close), min(dj.open, dj.close)
    t0, ts0 = dj.confirmed_at, dj.ts
    lt, ot = ctx.level_table, _ob_table(ctx)
    lv_ok, ob_ok = _allowed(ctx)

    live = lv_ok & (lt.conf <= ts0) & (lt.exp > t0) & (lt.broken > t0) & (lt.pierced > ts0)
    res = live & (lt.side == 1) & (dj.high >= lt.price - tol) & (hi_body <= lt.price)
    sup = live & (lt.side == -1) & (dj.low <= lt.price + tol) & (lo_body >= lt.price)
    ob_live = (ot.conf <= ts0) & (ot.inval > t0) & (ot.touched > ts0) & ob_ok
    res_ob = ob_live & (ot.sign == -1) & (dj.high >= ot.bottom - tol) & (hi_body <= ot.top)
    sup_ob = ob_live & (ot.sign == 1) & (dj.low <= ot.top + tol) & (lo_body >= ot.bottom)

    has_res, has_sup = bool(res.any() or res_ob.any()), bool(sup.any() or sup_ob.any())
    if has_res == has_sup:
        return None, []
    if has_res and dj.kind in ("GRAVESTONE", "LONG_LEGGED"):
        return "SHORT", [lt.levels[i].id for i in np.flatnonzero(res)] + [ot.obs[i].id for i in np.flatnonzero(res_ob)]
    if has_sup and dj.kind in ("DRAGONFLY", "LONG_LEGGED"):
        return "LONG", [lt.levels[i].id for i in np.flatnonzero(sup)] + [ot.obs[i].id for i in np.flatnonzero(sup_ob)]
    return None, []


def generate(ctx: Context) -> list[Setup]:
    cfg = ctx.cfg["strategies"][NAME]
    base = ctx.base
    step, window, nb = tf_ns(base.tf), int(cfg["confirm_window"]), len(base)
    out: list[Setup] = []
    for tf in cfg["doji_tfs"]:
        d = ctx.tfs[tf]
        for dj in ctx.dojis.get(tf, ()):
            direction, refs = doji_context(ctx, dj)
            if direction is None:
                continue
            short = direction == "SHORT"
            t0 = dj.confirmed_at
            deadline = t0 + window * step
            s = Setup(
                id=f"D_{dj.id}", strategy=NAME, direction=direction, armed_at=t0, expires_at=deadline,
                poi_ids=[dj.id] + refs,
                pre_rules=[("doji_valida", dj.id), ("doji_su_livello", refs[0]), ("corpo_dal_lato_giusto", dj.id)],
                confirm_rule="conferma_ltf_rifiuto", meta={"doji_tf": tf, "doji_kind": dj.kind})
            out.append(s)
            i0 = base.idx_from(t0)
            for q in range(i0, min(i0 + window, nb)):
                if base.ct[q] > deadline:
                    break
                cq = base.c[q]
                if (cq > dj.high) if short else (cq < dj.low):
                    s.cancel(int(base.ct[q]), "RIFIUTO_FALLITO")
                    break
                if (cq < dj.low) if short else (cq > dj.high):
                    entry = float(cq)
                    buf = cfg["stop_buffer_atr"] * d.atr[dj.idx]
                    if short:
                        stop = max(dj.high, float(base.h[i0:q + 1].max())) + buf
                        risk = stop - entry
                    else:
                        stop = min(dj.low, float(base.l[i0:q + 1].min())) - buf
                        risk = entry - stop
                    s.confirmed_at, s.confirm_ref = int(base.ct[q]), dj.id
                    s.entry_idx, s.entry, s.stop = q, entry, float(stop)
                    if not risk > 0:
                        s.reject_reason = "STOP_NON_VALIDO"
                    elif risk > cfg["max_stop_atr"] * d.atr[dj.idx]:
                        s.reject_reason = "STOP_TROPPO_AMPIO"
                    else:
                        s.rr = float(cfg["rr"])
                        s.target = entry - s.rr * risk if short else entry + s.rr * risk
                        s.target_ref = f"{s.rr:g}R"
                        s.rr_ok = True
                    break
    return out
