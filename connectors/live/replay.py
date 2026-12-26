"""Riproduce i CSV storici come se fossero un feed live, con un orologio simulato.

Serve a provare servizio e grafico senza un terminale collegato. Non fa trapelare il futuro:
restituisce solo le candele già chiuse all'orologio simulato.
"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

from engine.config import ROOT
from engine.tfdata import to_ns
from normalizers.ohlc import normalize
from normalizers.resample import resample
from ..ohlc.csv_dukascopy import DukascopyCSV

STEP_NS = 300 * 1_000_000_000
DAY_NS = 86400 * 1_000_000_000


class ReplaySource:
    def __init__(self, feed_cfg: dict, instruments: dict, data_dir: str = "data", start: str | None = None,
                 speed: float = 60.0, days_before_end: float = 10.0):
        self.feed_cfg, self.instruments = feed_cfg, instruments
        self.data_dir = Path(data_dir) if Path(data_dir).is_absolute() else ROOT / data_dir
        self.speed = float(speed)
        self.days_before_end = float(days_before_end)
        self._frames: dict[str, pd.DataFrame] = {}
        self._daily: dict[str, pd.DataFrame] = {}
        self._start_ns = to_ns(start) if start else None
        self._end_ns: int | None = None
        self._t0 = time.monotonic()

    def _frame(self, symbol: str) -> pd.DataFrame:
        if symbol not in self._frames:
            path = self.data_dir / f"{symbol}_5m.csv"
            if not path.exists():
                raise FileNotFoundError(f"Manca {path}: scarica lo storico con tools/download_dukascopy.py")
            raw = DukascopyCSV(str(path), self.feed_cfg, self.instruments.get(symbol, {})).fetch(symbol)
            df, _ = normalize(raw, "5m")
            self._frames[symbol] = df
            end = int(df.index.as_unit("ns").asi8[-1]) + STEP_NS
            self._end_ns = end if self._end_ns is None else min(self._end_ns, end)
            if self._start_ns is None:
                self._start_ns = end - int(self.days_before_end * 86400 * 1e9)
                self._t0 = time.monotonic()
        return self._frames[symbol]

    def now_ns(self) -> int:
        if self._start_ns is None:
            return 0
        t = self._start_ns + int((time.monotonic() - self._t0) * self.speed * 1e9)
        return min(t, self._end_ns) if self._end_ns is not None else t

    def fetch(self, symbol: str, bars: int) -> pd.DataFrame:
        df = self._frame(symbol)
        ts = df.index.as_unit("ns").asi8
        closed = df[ts + STEP_NS <= self.now_ns()].tail(int(bars))
        out = closed.reset_index().rename(columns={"ts": "time"})
        return out

    def daily_history(self, symbol: str, bars: int) -> pd.DataFrame | None:
        """Candele giornaliere di tutto lo storico disponibile, già chiuse all'orologio simulato."""
        if symbol not in self._daily:
            self._daily[symbol] = resample(self._frame(symbol), "1D", "5m")
        d = self._daily[symbol]
        closed = d[d.index.as_unit("ns").asi8 + DAY_NS <= self.now_ns()].tail(int(bars))
        return closed.reset_index().rename(columns={"ts": "time"})

    def meta(self, symbol: str) -> dict:
        return {"feed_id": f"replay:{symbol}_5m.csv", "connector": "replay", "mode": "REPLAY",
                "instrument_type": self.feed_cfg.get("instrument_type", "CFD"),
                "price_type": self.feed_cfg.get("price_type", "BID"), "source_tz": "UTC",
                "replay_speed": self.speed, "replay_finished": bool(self._end_ns and self.now_ns() >= self._end_ns)}

    def close(self) -> None:
        self._frames.clear()
        self._daily.clear()
