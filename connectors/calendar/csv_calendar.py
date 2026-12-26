"""Calendario economico da CSV locale (per backtest e test).

Colonne richieste: datetime_utc, currency, impact (HIGH/MEDIUM/LOW), title.
La copertura dichiarata va dal primo all'ultimo giorno presente nel file; le valute
coperte sono quelle presenti. `fetched_at` resta None: la freschezza non è verificabile.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from normalizers.calendar import CalendarFeed, normalize_events

DAY_NS = 86_400_000_000_000


class CalendarCSV:
    def __init__(self, path: str, currencies: list[str] | None = None):
        self.path = Path(path)
        self.declared = {c.upper() for c in currencies} if currencies else None

    def fetch(self, start_utc=None, end_utc=None) -> CalendarFeed:
        df = pd.read_csv(self.path)
        df.columns = [c.strip().lower() for c in df.columns]
        raw = pd.DataFrame({
            "time": pd.to_datetime(df["datetime_utc"], utc=True),
            "currency": df["currency"], "impact": df["impact"],
            "title": df["title"] if "title" in df else "",
        })
        ev = normalize_events(raw)
        if len(ev):
            start = (int(ev["time_ns"].iloc[0]) // DAY_NS) * DAY_NS
            end = (int(ev["time_ns"].iloc[-1]) // DAY_NS + 1) * DAY_NS
        else:
            start = end = 0
        cur = self.declared or set(ev["currency"].unique())
        return CalendarFeed(f"csv:{self.path.name}", ev, None, start, end, cur)
