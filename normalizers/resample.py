"""Costruzione dei timeframe superiori a partire dal timeframe base.

15m/30m/1H sono allineati all'ora UTC. 4H e 1D sono ancorati alle 17:00 di New York,
così la giornata coincide con quella del forex e non dipende dal provider.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.tfdata import tf_ns
from .sessions import HOUR, ny_offset_ns

ANCHOR = 17 * HOUR


def bin_starts(ts_ns: np.ndarray, tf: str) -> np.ndarray:
    step = tf_ns(tf)
    if step <= HOUR:
        return (ts_ns // step) * step
    off = ny_offset_ns(ts_ns)
    wall = ts_ns + off
    return ((wall - ANCHOR) // step) * step + ANCHOR - off


def resample(df: pd.DataFrame, tf: str, base_tf: str) -> pd.DataFrame:
    if tf == base_tf:
        return df
    ts = df.index.as_unit("ns").asi8
    cols = {
        "open": ("open", "first"), "high": ("high", "max"), "low": ("low", "min"),
        "close": ("close", "last"), "volume": ("volume", "sum"), "spread": ("spread", "mean"),
    }
    out = df.groupby(bin_starts(ts, tf), sort=True).agg(**cols)
    out.index = pd.to_datetime(out.index.to_numpy(dtype="int64"), unit="ns", utc=True).as_unit("ns")
    out.index.name = "ts"
    return out
