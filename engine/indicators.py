"""Indicatori di base. Tutti causali: il valore in i usa solo le candele <= i."""
from __future__ import annotations

import numpy as np


def atr(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int = 14) -> np.ndarray:
    """ATR di Wilder. NaN per le prime n-1 candele."""
    size = h.size
    out = np.full(size, np.nan)
    if size < n:
        return out
    tr = h - l
    if size > 1:
        pc = c[:-1]
        tr[1:] = np.maximum(tr[1:], np.maximum(np.abs(h[1:] - pc), np.abs(l[1:] - pc)))
    a = float(tr[:n].mean())
    out[n - 1] = a
    for i in range(n, size):
        a = (a * (n - 1) + tr[i]) / n
        out[i] = a
    return out
