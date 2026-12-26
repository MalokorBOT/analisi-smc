"""Fair Value Gap: pattern a 3 candele (i-1, i, i+1), noto alla chiusura di i+1.

Bullish: L[i+1] > H[i-1]  -> zona [H[i-1], L[i+1]]
Bearish: H[i+1] < L[i-1]  -> zona [H[i+1], L[i-1]]

Stati nel tempo:
  touched_at     primo ingresso del prezzo nella zona            (PARZIALE)
  mitigated_at   raggiunto il 50% della zona (CE)                (MITIGATO)
  invalidated_at chiusura del TF dell'FVG oltre il lato opposto  (INVALIDATO)
Tocco e mitigazione sono misurati sul TF base per avere l'orario preciso.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .tfdata import NEVER, TFData, epoch_s, first_true, tf_ns


@dataclass
class FVG:
    id: str
    tf: str
    direction: str       # "BULL" | "BEAR"
    idx: int             # candela centrale
    ts: int
    top: float
    bottom: float
    ce: float
    across_gap: bool
    confirmed_idx: int
    confirmed_at: int
    touched_at: int = NEVER
    mitigated_at: int = NEVER
    invalidated_at: int = NEVER

    def status(self, t: int) -> str:
        if self.invalidated_at <= t:
            return "INVALIDATO"
        if self.mitigated_at <= t:
            return "MITIGATO"
        if self.touched_at <= t:
            return "PARZIALE"
        return "APERTO"


def detect_fvgs(d: TFData, base: TFData, min_size_atr: float = 0.25) -> list[FVG]:
    n = len(d)
    out: list[FVG] = []
    if n < 3:
        return out
    step = tf_ns(d.tf)
    i = np.arange(1, n - 1)
    bull = d.l[i + 1] > d.h[i - 1]
    bear = d.h[i + 1] < d.l[i - 1]
    nb = len(base)
    for m in i[bull | bear]:
        m = int(m)
        is_bull = bool(d.l[m + 1] > d.h[m - 1])
        bottom, top = (d.h[m - 1], d.l[m + 1]) if is_bull else (d.h[m + 1], d.l[m - 1])
        a = d.atr[m]
        if np.isnan(a) or (top - bottom) < min_size_atr * a:
            continue
        bottom, top = float(bottom), float(top)
        ce = (top + bottom) / 2
        gap = bool((d.ts[m] - d.ts[m - 1] != step) or (d.ts[m + 1] - d.ts[m] != step))
        f = FVG(f"fvg_{d.tf}_{epoch_s(d.ts[m])}", d.tf, "BULL" if is_bull else "BEAR", m, int(d.ts[m]),
                top, bottom, ce, gap, m + 1, int(d.ct[m + 1]))
        b0 = base.idx_from(f.confirmed_at)
        if is_bull:
            ti = first_true(lambda a_, b_: base.l[a_:b_] < top, b0, nb)
            mi = first_true(lambda a_, b_: base.l[a_:b_] <= ce, ti, nb) if ti >= 0 else -1
            ii = first_true(lambda a_, b_: d.c[a_:b_] < bottom, m + 2, n)
        else:
            ti = first_true(lambda a_, b_: base.h[a_:b_] > bottom, b0, nb)
            mi = first_true(lambda a_, b_: base.h[a_:b_] >= ce, ti, nb) if ti >= 0 else -1
            ii = first_true(lambda a_, b_: d.c[a_:b_] > top, m + 2, n)
        if ti >= 0:
            f.touched_at = int(base.ct[ti])
        if mi >= 0:
            f.mitigated_at = int(base.ct[mi])
        if ii >= 0:
            f.invalidated_at = int(d.ct[ii])
        out.append(f)
    return out


def fill_pct(f: FVG, base: TFData, t: int) -> float:
    """Percentuale di riempimento della zona al tempo t (0-100)."""
    a, b = base.idx_from(f.confirmed_at), base.idx_asof(t) + 1
    if b <= a or f.top <= f.bottom:
        return 0.0
    if f.direction == "BULL":
        pen = f.top - float(base.l[a:b].min())
    else:
        pen = float(base.h[a:b].max()) - f.bottom
    return round(100.0 * min(max(pen / (f.top - f.bottom), 0.0), 1.0), 1)
