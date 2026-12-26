"""Doji: rilevamento oggettivo e classificazione.

R = H - L, B = |C - O|, U = H - max(O,C), W = min(O,C) - L
Doji:        R > 0, B/R <= body_ratio_max, R >= min_range_atr * ATR
GRAVESTONE:  U/R >= long_shadow_ratio
DRAGONFLY:   W/R >= long_shadow_ratio
LONG_LEGGED: tutte le altre
cluster = almeno `cluster_max` doji nelle ultime `cluster_window` candele (compressione: da scartare)
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .tfdata import TFData, epoch_s


@dataclass
class Doji:
    id: str
    tf: str
    idx: int
    ts: int
    confirmed_at: int
    kind: str
    body_ratio: float
    open: float
    high: float
    low: float
    close: float
    cluster: bool


def detect_dojis(d: TFData, cfg: dict) -> list[Doji]:
    r = d.h - d.l
    with np.errstate(divide="ignore", invalid="ignore"):
        body = np.where(r > 0, np.abs(d.c - d.o) / r, np.inf)
        up = np.where(r > 0, (d.h - np.maximum(d.o, d.c)) / r, 0.0)
        dn = np.where(r > 0, (np.minimum(d.o, d.c) - d.l) / r, 0.0)
    is_doji = (r > 0) & (body <= cfg["body_ratio_max"]) & ~np.isnan(d.atr) & (r >= cfg["min_range_atr"] * d.atr)
    w = int(cfg["cluster_window"])
    csum = np.cumsum(is_doji.astype("int64"))
    prev = np.concatenate([np.zeros(w, dtype="int64"), csum[:-w]]) if csum.size > w else np.zeros(csum.size, dtype="int64")
    cluster = (csum - prev) >= int(cfg["cluster_max"])
    out: list[Doji] = []
    ls = cfg["long_shadow_ratio"]
    for i in np.flatnonzero(is_doji):
        i = int(i)
        kind = "GRAVESTONE" if up[i] >= ls else "DRAGONFLY" if dn[i] >= ls else "LONG_LEGGED"
        out.append(Doji(f"dj_{d.tf}_{epoch_s(d.ts[i])}", d.tf, i, int(d.ts[i]), int(d.ct[i]), kind,
                        round(float(body[i]), 4), float(d.o[i]), float(d.h[i]), float(d.l[i]), float(d.c[i]),
                        bool(cluster[i])))
    return out
