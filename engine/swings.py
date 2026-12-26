"""Swing High / Swing Low con frattale a k candele per lato.

SH(i): H[i] >  max(H[i-k..i-1])  e  H[i] >= max(H[i+1..i+k])
SL(i): L[i] <  min(L[i-k..i-1])  e  L[i] <= min(L[i+1..i+k])
Lo swing è noto solo alla chiusura della candela i+k.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .tfdata import NEVER, TFData, epoch_s


@dataclass
class Swing:
    id: str
    tf: str
    kind: str            # "H" | "L"
    idx: int
    ts: int
    price: float
    confirmed_idx: int
    confirmed_at: int
    superseded_at: int = NEVER   # quando uno swing dello stesso tipo, più estremo, lo sostituisce


def raw_fractals(h: np.ndarray, l: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    n = h.size
    is_h = np.zeros(n, dtype=bool)
    is_l = np.zeros(n, dtype=bool)
    if n < 2 * k + 1:
        return is_h, is_l
    hw = sliding_window_view(h, k).max(axis=1)   # hw[j] = max(h[j .. j+k-1])
    lw = sliding_window_view(l, k).min(axis=1)
    i = np.arange(k, n - k)
    is_h[i] = (h[i] > hw[i - k]) & (h[i] >= hw[i + 1])
    is_l[i] = (l[i] < lw[i - k]) & (l[i] <= lw[i + 1])
    return is_h, is_l


def detect_swings(d: TFData, k: int = 3, min_dist_atr: float = 0.5) -> list[Swing]:
    """Frattali filtrati, elaborati in ordine di conferma (quindi causali).

    - Filtro rumore: scartato se dista meno di min_dist_atr * ATR dall'ultimo swing opposto.
    - Alternanza: due swing consecutivi dello stesso tipo -> resta il più estremo
      (il precedente viene marcato `superseded_at`, quello meno estremo viene scartato).
    """
    is_h, is_l = raw_fractals(d.h, d.l, k)
    out: list[Swing] = []
    last: Swing | None = None
    last_kind: dict[str, Swing | None] = {"H": None, "L": None}
    for i in np.flatnonzero(is_h | is_l):
        i = int(i)
        for kind in (("H",) if is_h[i] else ()) + (("L",) if is_l[i] else ()):
            price = float(d.h[i] if kind == "H" else d.l[i])
            a = d.atr[i]
            opp = last_kind["L" if kind == "H" else "H"]
            if opp is not None and not np.isnan(a) and abs(price - opp.price) < min_dist_atr * a:
                continue
            conf = int(d.ct[i + k])
            if last is not None and last.kind == kind:
                if not (price > last.price if kind == "H" else price < last.price):
                    continue
                last.superseded_at = conf
            s = Swing(f"sw_{d.tf}_{kind}_{epoch_s(d.ts[i])}", d.tf, kind, i, int(d.ts[i]), price, i + k, conf)
            out.append(s)
            last = s
            last_kind[kind] = s
    return out
