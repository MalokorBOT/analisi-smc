"""Fixture comuni: candele costruite a mano e serie sintetica a 5 minuti."""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.tfdata import TFData
from normalizers.sessions import ny_wall_ns, wall_hour, wall_weekday

FREQ = {"5m": "5min", "15m": "15min", "1H": "1h", "4H": "4h"}


def make_frame(rows, tf="1H", start="2024-01-02 00:00") -> pd.DataFrame:
    """rows: lista di (open, high, low, close)."""
    idx = pd.date_range(start, periods=len(rows), freq=FREQ[tf], tz="UTC").as_unit("ns")
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx, dtype="float64")
    df["volume"] = 1.0
    df["spread"] = np.nan
    df.index.name = "ts"
    return df


def make_tf(rows, tf="1H", atr_period=3, start="2024-01-02 00:00") -> TFData:
    return TFData.from_frame(make_frame(rows, tf, start), tf, atr_period)


def from_closes(closes, half_range=0.5, **kw) -> TFData:
    return make_tf([(c, c + half_range, c - half_range, c) for c in closes], **kw)


def synth_5m(days=40, seed=7, start="2024-01-07 22:00", price=1.10, vol=0.00025) -> pd.DataFrame:
    """Random walk a 5 minuti con regimi di trend, sessioni e impulsi; weekend rimossi.

    Serve solo a esercitare il codice: i risultati di un backtest su questi dati non dicono nulla.
    """
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=days * 288, freq="5min", tz="UTC").as_unit("ns")
    wall = ny_wall_ns(idx.asi8)
    wd, hh = wall_weekday(wall), wall_hour(wall)
    idx = idx[~((wd == 5) | ((wd == 4) & (hh >= 17)) | ((wd == 6) & (hh < 17)))]
    n = len(idx)
    hh = wall_hour(ny_wall_ns(idx.asi8))
    mult = np.where((hh >= 3) & (hh < 17), 1.5, 0.7)
    regime = np.repeat(rng.normal(0, 0.12 * vol, n // 400 + 1), 400)[:n]
    impulse = np.where(rng.random(n) < 0.012, 4.0, 1.0)
    steps = rng.normal(regime[:, None] / 5, (mult * impulse * vol / np.sqrt(5))[:, None], (n, 5))
    path = price + np.cumsum(steps.ravel()).reshape(n, 5)
    close = path[:, -1]
    open_ = np.concatenate([[price], close[:-1]])
    high = np.maximum(open_, path.max(axis=1))
    low = np.minimum(open_, path.min(axis=1))
    df = pd.DataFrame({"open": open_, "high": high, "low": low, "close": close,
                       "volume": rng.integers(50, 500, n).astype("float64"), "spread": np.nan}, index=idx)
    df.index.name = "ts"
    return df
