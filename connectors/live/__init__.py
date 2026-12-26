"""Fonti live: stessa interfaccia per il terminale MT5 e per la riproduzione dei CSV."""
from __future__ import annotations

from typing import Protocol

import pandas as pd


class LiveSource(Protocol):
    def now_ns(self) -> int:
        """Orologio della fonte in ns UTC (reale per MT5, simulato per il replay)."""

    def fetch(self, symbol: str, bars: int) -> pd.DataFrame:
        """Ultime candele grezze: colonne time (UTC), open, high, low, close, [volume], [spread].
        Può contenere la candela in formazione: la scarta il servizio."""

    def meta(self, symbol: str) -> dict:
        """feed_id, connector, mode, instrument_type, price_type, source_tz e controlli della fonte."""

    def close(self) -> None: ...

    # Facoltativo: daily_history(symbol, bars) -> candele giornaliere native (time UTC, open, high, low, close)
    # più vecchie di quelle base. Servono alla struttura del 1D, che con pochi mesi di storia non è stabile.


def make_live_source(kind: str, feeds: dict, instruments: dict, **kw) -> LiveSource:
    if kind == "replay":
        from .replay import ReplaySource
        return ReplaySource(feeds["replay"], instruments, **kw)
    if kind == "mt5":
        from .mt5_terminal import MT5Source
        src = MT5Source(feeds["mt5_live"], instruments)
        if kw.get("catalog"):                          # elenco letto dal terminale invece che dai file del progetto
            src.load_catalog(kw["catalog"], kw.get("local"))
        return src
    raise KeyError(f"Fonte live sconosciuta: {kind}. Disponibili: replay, mt5")
