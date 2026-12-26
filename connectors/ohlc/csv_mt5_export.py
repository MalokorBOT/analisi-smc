"""CSV esportati da MetaTrader 5 (Simboli -> Barre -> Esporta).

Colonne tipiche, separate da tabulazione:
  <DATE> <TIME> <OPEN> <HIGH> <LOW> <CLOSE> <TICKVOL> <VOL> <SPREAD>
Gli orari sono nel fuso del server del broker: va dichiarato in feeds.yaml (source_tz).
Lo spread è in punti e viene convertito in prezzo con `point` dello strumento.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..base import clip_time, localize


class MT5ExportCSV:
    def __init__(self, path: str, feed_cfg: dict | None = None, instrument: dict | None = None):
        self.path = Path(path)
        self.feed_cfg = feed_cfg or {}
        self.source_tz = self.feed_cfg.get("source_tz", "NY+7")
        self.point = float((instrument or {}).get("point", 0.0))

    def meta(self) -> dict:
        return {
            "feed_id": f"csv_mt5:{self.path.name}",
            "connector": "csv_mt5_export",
            "instrument_type": self.feed_cfg.get("instrument_type", "CFD"),
            "price_type": self.feed_cfg.get("price_type", "BID"),
            "source_tz": self.source_tz,
        }

    def fetch(self, symbol: str = "", start_utc=None, end_utc=None) -> pd.DataFrame:
        df = pd.read_csv(self.path, sep=None, engine="python")
        df.columns = [c.strip().strip("<>").lower() for c in df.columns]
        if "date" not in df or "time" not in df:
            raise ValueError(f"Attese le colonne <DATE> e <TIME> in {self.path.name}: {list(df.columns)}")
        naive = pd.to_datetime(df["date"].astype(str).str.replace(".", "-", regex=False) + " " + df["time"].astype(str))
        out = pd.DataFrame({"time": localize(naive, self.source_tz)})
        for c in ("open", "high", "low", "close"):
            out[c] = df[c].to_numpy()
        out["volume"] = df["tickvol"].to_numpy() if "tickvol" in df else 0.0
        if "spread" in df and self.point > 0:
            out["spread"] = df["spread"].to_numpy() * self.point
        out = out[out["time"].notna()]
        return clip_time(out, start_utc, end_utc)
