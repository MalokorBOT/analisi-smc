"""Simulazione dell'esito di un trade sulle candele base (prezzi bid + spread).

Regole prudenziali:
- Long: si entra in ask (close + spread), si esce in bid.
- Short: si entra in bid, si esce in ask (bid + spread).
- Se stop e target cadono nella stessa candela, vale lo stop.
- Se la candela apre già oltre lo stop, si esce all'apertura (gap sfavorevole).
- Il risultato è in R, dove 1R = distanza pianificata tra ingresso e stop.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from engine.tfdata import TFData, first_true


@dataclass
class Fill:
    exit_idx: int
    exit_price: float
    outcome: str          # TP | SL | SL_GAP | TIMEOUT | OPEN
    r: float


def spread_series(base: TFData, typical: float | None) -> np.ndarray:
    fallback = float(typical or 0.0)
    return np.where(np.isnan(base.spread), fallback, base.spread)


def simulate(base: TFData, sp: np.ndarray, i: int, direction: str, entry: float, stop: float, target: float,
             max_hold: int) -> Fill:
    n = len(base)
    end = min(n, i + 1 + max_hold)
    long = direction == "LONG"
    risk = (entry - stop) if long else (stop - entry)
    if long:
        fill_in = entry + sp[i]
        hit = first_true(lambda a, b: (base.l[a:b] <= stop) | (base.h[a:b] >= target), i + 1, end)
    else:
        fill_in = entry
        hit = first_true(lambda a, b: (base.h[a:b] + sp[a:b] >= stop) | (base.l[a:b] + sp[a:b] <= target), i + 1, end)

    if hit < 0:
        if end - (i + 1) < max_hold:          # dati finiti prima della scadenza
            return Fill(n - 1, float("nan"), "OPEN", float("nan"))
        last = end - 1
        px = float(base.c[last]) if long else float(base.c[last] + sp[last])
        outcome = "TIMEOUT"
    else:
        last = hit
        if long:
            if base.l[hit] <= stop:
                px, outcome = float(min(stop, base.o[hit])), ("SL_GAP" if base.o[hit] < stop else "SL")
            else:
                px, outcome = float(target), "TP"
        else:
            ask_o = float(base.o[hit] + sp[hit])
            if base.h[hit] + sp[hit] >= stop:
                px, outcome = float(max(stop, ask_o)), ("SL_GAP" if ask_o > stop else "SL")
            else:
                px, outcome = float(target), "TP"
    r = (px - fill_in) / risk if long else (fill_in - px) / risk
    return Fill(int(last), px, outcome, float(r))
