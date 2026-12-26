"""CSV storici Dukascopy (export dal sito o da strumenti come dukascopy-node).

Formati riconosciuti per la colonna tempo:
  - "Gmt time"   : 31.12.2024 22:00:00.000
  - "Local time" : 31.12.2024 23:00:00.000 GMT+0100
  - "timestamp"  : epoch in millisecondi
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..base import clip_time, localize

TIME_COLS = ("gmt time", "local time", "timestamp", "time", "datetime", "date")


class DukascopyCSV:
    def __init__(self, path: str, feed_cfg: dict | None = None, instrument: dict | None = None):
        self.path = Path(path)
        self.feed_cfg = feed_cfg or {}
        self.source_tz = self.feed_cfg.get("source_tz", "UTC")

    def meta(self) -> dict:
        return {
            "feed_id": f"csv_dukascopy:{self.path.name}",
            "connector": "csv_dukascopy",
            "instrument_type": self.feed_cfg.get("instrument_type", "CFD"),
            "price_type": self.feed_cfg.get("price_type", "BID"),
            "source_tz": self.source_tz,
        }

    def fetch(self, symbol: str = "", start_utc=None, end_utc=None) -> pd.DataFrame:
        df = pd.read_csv(self.path)
        low = {c.lower().strip(): c for c in df.columns}
        tcol = next((low[k] for k in TIME_COLS if k in low), None)
        if tcol is None:
            raise ValueError(f"Colonna tempo non trovata in {self.path.name}: {list(df.columns)}")
        s = df[tcol]
        if pd.api.types.is_numeric_dtype(s):
            time = pd.to_datetime(s, unit="ms", utc=True)
        else:
            txt = s.astype(str).str.strip()
            if txt.str.contains("GMT", regex=False).any():
                time = pd.to_datetime(txt.str.replace(" GMT", "", regex=False),
                                      format="%d.%m.%Y %H:%M:%S.%f%z", utc=True)
            else:
                try:
                    naive = pd.to_datetime(txt, format="%d.%m.%Y %H:%M:%S.%f")
                except ValueError:
                    naive = pd.to_datetime(txt)
                time = naive.dt.tz_convert("UTC") if naive.dt.tz is not None else localize(naive, self.source_tz)
        out = pd.DataFrame({"time": pd.DatetimeIndex(time)})
        for c in ("open", "high", "low", "close", "volume"):
            if c in low:
                out[c] = df[low[c]].to_numpy()
        return clip_time(out, start_utc, end_utc)
