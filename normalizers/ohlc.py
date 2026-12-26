"""Da frame grezzo del connettore allo schema canonico.

Schema canonico: indice `ts` (apertura candela, UTC, ns) e colonne
open, high, low, close, volume, spread (float64; spread NaN se la fonte non lo fornisce).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.tfdata import tf_ns
from .resample import resample

COLS = ["open", "high", "low", "close", "volume", "spread"]


def normalize(raw: pd.DataFrame, base_tf: str = "5m", drop_flat: bool = True) -> tuple[pd.DataFrame, dict]:
    """`raw` deve avere la colonna `time` (datetime UTC) e open/high/low/close."""
    rep = {"rows_in": int(len(raw))}
    df = raw.copy()
    for c in COLS:
        if c not in df:
            df[c] = 0.0 if c == "volume" else np.nan
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    df = df.dropna(subset=["time", "open", "high", "low", "close"])
    idx = pd.DatetimeIndex(df["time"])
    idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    df.index = idx.as_unit("ns")
    df.index.name = "ts"
    df = df[COLS].sort_index()

    dup = df.index.duplicated(keep="last")
    rep["dropped_duplicates"] = int(dup.sum())
    df = df[~dup]

    if drop_flat:  # candele piatte a volume zero: mercato chiuso (tipiche di Dukascopy)
        flat = (df["high"] == df["low"]) & (df["volume"] == 0) & (df["volume"].notna())
        rep["dropped_flat"] = int(flat.sum())
        df = df[~flat]

    bad = (df["high"] < df[["open", "close"]].max(axis=1)) | (df["low"] > df[["open", "close"]].min(axis=1))
    rep["fixed_ohlc"] = int(bad.sum())
    if bad.any():  # high/low incoerenti: li riallineo a open/close invece di scartare la candela
        df.loc[bad, "high"] = df.loc[bad, ["open", "high", "close"]].max(axis=1)
        df.loc[bad, "low"] = df.loc[bad, ["open", "low", "close"]].min(axis=1)

    if len(df) > 2:
        vals, counts = np.unique(np.diff(df.index.asi8), return_counts=True)
        step = int(vals[np.argmax(counts)])       # passo più frequente: robusto a weekend e buchi
        if step > tf_ns(base_tf):
            raise ValueError(f"I dati hanno passo {step // 10**9}s, più largo del timeframe base {base_tf}")
        if step < tf_ns(base_tf):
            df = resample(df, base_tf, base_tf="__input__")
    rep["rows_out"] = int(len(df))
    return df, rep
