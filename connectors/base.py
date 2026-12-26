"""Interfacce comuni dei connettori. I connettori fanno solo I/O: niente logica di analisi."""
from __future__ import annotations

from typing import Protocol

import pandas as pd

from normalizers.calendar import CalendarFeed


class OHLCConnector(Protocol):
    def fetch(self, symbol: str, start_utc=None, end_utc=None) -> pd.DataFrame:
        """Frame grezzo con colonne time (UTC), open, high, low, close, [volume], [spread]."""

    def meta(self) -> dict:
        """feed_id, connector, instrument_type, price_type, source_tz."""


class CalendarConnector(Protocol):
    def fetch(self, start_utc=None, end_utc=None) -> CalendarFeed:
        """Eventi normalizzati con metadati di freschezza e copertura."""


def _utc(x) -> pd.Timestamp:
    t = pd.Timestamp(x)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def clip_time(df: pd.DataFrame, start_utc, end_utc) -> pd.DataFrame:
    """Tiene le candele con start <= time < end. Accetta istanti con o senza fuso (senza = UTC)."""
    if start_utc is not None:
        df = df[df["time"] >= _utc(start_utc)]
    if end_utc is not None:
        df = df[df["time"] < _utc(end_utc)]
    return df


def localize(naive: pd.Series, source_tz: str) -> pd.DatetimeIndex:
    """Orari senza fuso -> UTC. 'NY+7' = orario server MT5 (New York + 7 ore)."""
    idx = pd.DatetimeIndex(naive)
    if source_tz.upper() == "UTC":
        return idx.tz_localize("UTC")
    if source_tz.upper() == "NY+7":
        ny = (idx - pd.Timedelta(hours=7)).tz_localize("America/New_York", ambiguous="NaT", nonexistent="shift_forward")
        return ny.tz_convert("UTC")
    return idx.tz_localize(source_tz, ambiguous="NaT", nonexistent="shift_forward").tz_convert("UTC")
