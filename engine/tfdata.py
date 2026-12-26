"""Contenitore numpy per un timeframe e utilità temporali comuni.

Tutti i tempi interni sono int64 in nanosecondi UTC. `ts` è l'apertura della candela,
`ct` la chiusura. Un evento "mai avvenuto" vale NEVER.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .indicators import atr as _atr

NEVER = int(np.iinfo(np.int64).max)
NS = 1_000_000_000
TF_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1H": 3600, "4H": 14400, "1D": 86400}


def tf_ns(tf: str) -> int:
    return TF_SECONDS[tf] * NS


def to_ns(x) -> int:
    t = pd.Timestamp(x)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return int(t.as_unit("ns").value)


def iso(t) -> str | None:
    if t is None or int(t) == NEVER:
        return None
    return pd.Timestamp(int(t), unit="ns", tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch_s(t) -> int:
    return int(t) // NS


def first_true(cond, start: int, n: int, chunk: int = 256) -> int:
    """Primo indice i in [start, n) con cond(a, b)[i - a] vero, altrimenti -1.

    `cond(a, b)` restituisce un array booleano per la fetta [a, b). La finestra
    raddoppia a ogni passo: la ricerca costa poco quando l'evento è vicino.
    """
    a = max(int(start), 0)
    while a < n:
        b = min(n, a + chunk)
        hit = np.flatnonzero(cond(a, b))
        if hit.size:
            return a + int(hit[0])
        a = b
        chunk *= 2
    return -1


@dataclass
class TFData:
    tf: str
    ts: np.ndarray
    ct: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    volume: np.ndarray
    spread: np.ndarray
    atr: np.ndarray

    @classmethod
    def from_frame(cls, df: pd.DataFrame, tf: str, atr_period: int = 14) -> "TFData":
        ts = df.index.as_unit("ns").asi8.copy()
        f = lambda col: df[col].to_numpy(dtype="float64", copy=True)
        o, h, l, c = f("open"), f("high"), f("low"), f("close")
        vol = f("volume") if "volume" in df else np.zeros(ts.size)
        spr = f("spread") if "spread" in df else np.full(ts.size, np.nan)
        return cls(tf, ts, ts + tf_ns(tf), o, h, l, c, vol, spr, _atr(h, l, c, atr_period))

    def __len__(self) -> int:
        return int(self.ts.size)

    def idx_asof(self, t: int) -> int:
        """Indice dell'ultima candela chiusa al tempo t (-1 se nessuna)."""
        return int(np.searchsorted(self.ct, t, side="right")) - 1

    def idx_from(self, t: int) -> int:
        """Indice della prima candela che apre al tempo t o dopo."""
        return int(np.searchsorted(self.ts, t, side="left"))
