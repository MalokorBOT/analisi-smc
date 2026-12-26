"""Strategia B: AMD / Power of 3 su range.

  Accumulazione: box delle ultime `box_len` candele 1H chiuse, largo <= box_max_width_atr * ATR(1H)
  Manipolazione: una candela 15m esce da un lato del box di almeno sweep_min_atr * ATR(1H)
                 e il prezzo richiude dentro il box entro `reentry_candles` candele 15m
  Conferma:      CHoCH/MSS opposto allo sweep su 5m/15m, la cui gamba parte dallo sweep
  Distribuzione: target sul lato opposto del box; stop oltre l'estremo dello sweep
  R:R sotto min_rr -> NO_TRADE
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..context import Context
from ..tfdata import epoch_s
from .base import Setup, atr_asof, confirm_deadline, entry_at, ltf_confirmation

NAME = "B"


def generate(ctx: Context) -> list[Setup]:
    cfg = ctx.cfg["strategies"][NAME]
    d1, d15, base = ctx.tfs[cfg["box_tf"]], ctx.tfs[cfg["sweep_tf"]], ctx.base
    n15 = len(d15)
    out: list[Setup] = []
    if n15 < 2 or len(d1) < cfg["box_len"]:
        return out

    n_box = int(cfg["box_len"])
    roll_h = pd.Series(d1.h).rolling(n_box).max().to_numpy()
    roll_l = pd.Series(d1.l).rolling(n_box).min().to_numpy()
    j1 = np.searchsorted(d1.ct, d15.ts, side="right") - 1      # ultima 1H chiusa all'apertura della 15m
    ok = j1 >= 0
    jj = np.where(ok, j1, 0)
    bh, bl, a1 = roll_h[jj], roll_l[jj], d1.atr[jj]
    with np.errstate(invalid="ignore"):
        valid = ok & ~np.isnan(bh) & ~np.isnan(a1) & ((bh - bl) <= cfg["box_max_width_atr"] * a1)
        tol = cfg["sweep_min_atr"] * a1
        prev_c = np.concatenate([[np.nan], d15.c[:-1]])
        cand_h = valid & (d15.h > bh + tol) & (prev_c <= bh) & (d15.l >= bl)
        cand_l = valid & (d15.l < bl - tol) & (prev_c >= bl) & (d15.h <= bh)

    reentry, window = int(cfg["reentry_candles"]), int(cfg["confirm_window"])
    skip_until = 0
    for m in np.flatnonzero(cand_h | cand_l):
        m = int(m)
        if m < skip_until:
            continue
        high = bool(cand_h[m])
        box_h, box_l = float(bh[m]), float(bl[m])
        r = next((q for q in range(m, min(m + reentry, n15))
                  if (d15.c[q] < box_h if high else d15.c[q] > box_l)), None)
        if r is None:
            skip_until = m + reentry
            continue
        skip_until = r + 1
        armed, t_open = int(d15.ct[r]), int(d15.ts[m])
        ext0 = float(d15.h[m:r + 1].max() if high else d15.l[m:r + 1].min())
        side = "HIGH" if high else "LOW"
        s = Setup(
            id=f"B_{epoch_s(t_open)}_{side}", strategy=NAME, direction="SHORT" if high else "LONG",
            armed_at=armed, expires_at=confirm_deadline(cfg["ltf_tfs"], armed, window),
            poi_ids=[f"box_{cfg['box_tf']}_{epoch_s(d1.ts[j1[m]])}"],
            pre_rules=[("range_1h_valido", None), (f"sweep_lato_{side.lower()}", None), ("rientro_nel_box", None)],
            confirm_rule="conferma_ltf_choch",
            meta={"box_high": box_h, "box_low": box_l, "sweep_extreme": ext0})
        out.append(s)

        def from_sweep(ev, tf, _t=t_open, _h=high, _bh=box_h, _bl=box_l):
            if ctx.tfs[tf].ts[ev.origin_idx] < _t:
                return False
            return ev.origin_price > _bh if _h else ev.origin_price < _bl

        ev = ltf_confirmation(ctx, cfg["ltf_tfs"], "BEAR" if high else "BULL", t_open, armed, window, from_sweep)
        t_end = max(ev.confirmed_at, armed) if ev else s.expires_at
        i_end = d15.idx_asof(t_end)
        beyond = (d15.c[r + 1:i_end + 1] > ext0) if high else (d15.c[r + 1:i_end + 1] < ext0)
        if beyond.any():
            s.cancel(int(d15.ct[r + 1 + int(np.argmax(beyond))]), "SWEEP_SUPERATO")
            continue
        if ev is None:
            continue
        tc = t_end
        ent = entry_at(ctx, tc)
        if ent is None:
            s.cancel(tc, "CANDELA_BASE_MANCANTE")
            continue
        j, entry = ent
        i0 = base.idx_from(t_open)
        buf = cfg["stop_buffer_atr"] * atr_asof(ctx, cfg["sweep_tf"], tc)
        if high:
            stop, target = float(base.h[i0:j + 1].max()) + buf, box_l
            risk, reward = stop - entry, entry - target
        else:
            stop, target = float(base.l[i0:j + 1].min()) - buf, box_h
            risk, reward = entry - stop, target - entry
        s.confirmed_at, s.confirm_ref, s.entry_idx, s.entry, s.stop = tc, ev.id, j, entry, float(stop)
        s.target, s.target_ref = float(target), "box_low" if high else "box_high"
        if not risk > 0:
            s.reject_reason = "STOP_NON_VALIDO"
            continue
        s.rr = round(reward / risk, 2)
        if s.rr < cfg["min_rr"]:
            s.reject_reason = "RR_INSUFFICIENTE"
            continue
        s.rr_ok = True
    return out
