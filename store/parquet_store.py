"""Cache locale delle candele normalizzate, un file Parquet per feed/simbolo/timeframe."""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent / "data" / "store"


def _path(feed_id: str, symbol: str, tf: str) -> Path:
    safe = lambda text: re.sub(r"[^A-Za-z0-9_.-]+", "_", text)       # i nomi dei broker possono avere # ! + e simili
    return ROOT / safe(feed_id) / f"{safe(symbol)}_{tf}.parquet"


def save(df: pd.DataFrame, feed_id: str, symbol: str, tf: str) -> Path:
    p = _path(feed_id, symbol, tf)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p)
    return p


def load(feed_id: str, symbol: str, tf: str) -> pd.DataFrame | None:
    p = _path(feed_id, symbol, tf)
    if not p.exists():
        return None
    df = pd.read_parquet(p)
    df.index = pd.DatetimeIndex(df.index).as_unit("ns")
    df.index.name = "ts"
    return df
