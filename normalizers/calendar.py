"""Eventi di calendario in forma canonica."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass
class CalendarFeed:
    """Eventi normalizzati + metadati di freschezza e copertura.

    events: colonne time_ns (int64 UTC), currency, impact (HIGH/MEDIUM/LOW), title.
    fetched_at: quando il feed è stato scaricato (None = sconosciuto).
    """
    source: str
    events: pd.DataFrame
    fetched_at: int | None
    coverage_start: int
    coverage_end: int
    currencies: set = field(default_factory=set)
    windows: list | None = None     # intervalli [inizio, fine) coperti; None = uno solo, coverage_start..coverage_end

    def _windows(self) -> np.ndarray:
        w = self.windows if self.windows else [(self.coverage_start, self.coverage_end)]
        return np.asarray(sorted(w), dtype="int64").reshape(-1, 2)

    def covers(self, t0, t1) -> np.ndarray:
        """True dove l'intero intervallo [t0, t1] cade dentro una sola finestra coperta (accetta array)."""
        w = self._windows()
        t0, t1 = np.atleast_1d(np.asarray(t0, dtype="int64")), np.atleast_1d(np.asarray(t1, dtype="int64"))
        k = np.searchsorted(w[:, 0], t0, "right") - 1
        ok = k >= 0
        k = np.clip(k, 0, len(w) - 1)
        return ok & (t0 >= w[k, 0]) & (t1 <= w[k, 1])


def merge_windows(windows: list) -> list:
    """Unisce finestre contigue o sovrapposte: un buco tra due settimane resta un buco."""
    out: list = []
    for a, b in sorted(windows):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((int(a), int(b)))
    return out


def normalize_events(raw: pd.DataFrame) -> pd.DataFrame:
    """`raw`: colonne time (datetime UTC), currency, impact, title."""
    t = pd.DatetimeIndex(raw["time"])
    t = t.tz_localize("UTC") if t.tz is None else t.tz_convert("UTC")
    out = pd.DataFrame({
        "time_ns": t.as_unit("ns").asi8,
        "currency": raw["currency"].astype(str).str.upper().str.strip().to_numpy(),
        "impact": raw["impact"].astype(str).str.upper().str.strip().to_numpy(),
        "title": raw["title"].astype(str).to_numpy() if "title" in raw else "",
    })
    return out.sort_values("time_ns").reset_index(drop=True)


def empty_events() -> pd.DataFrame:
    return pd.DataFrame({"time_ns": np.array([], dtype="int64"), "currency": [], "impact": [], "title": []})
