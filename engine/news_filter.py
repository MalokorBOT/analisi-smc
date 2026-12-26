"""Filtro calendario macro. Non restituisce mai un "via libera" implicito.

VERIFICATO_OK  feed presente, fresco, copre valute e finestra, nessun evento vicino
BLOCCATO_NEWS  evento ad alto impatto entro la finestra [-before, +after]
DATI_ASSENTI   feed mancante, scaduto, di freschezza ignota, o che non copre valuta/finestra
"""
from __future__ import annotations

import numpy as np

from normalizers.calendar import CalendarFeed
from .tfdata import iso

OK, BLOCKED, ABSENT = 0, 1, 2
STATUS = {OK: "VERIFICATO_OK", BLOCKED: "BLOCCATO_NEWS", ABSENT: "DATI_ASSENTI"}
MIN = 60_000_000_000
HOUR = 60 * MIN


def _relevant(feed: CalendarFeed, currencies: list[str], cfg: dict):
    ev = feed.events
    m = ev["currency"].isin([c.upper() for c in currencies]) & ev["impact"].isin(cfg["impact"])
    return ev[m]


def news_state(feed: CalendarFeed | None, t: int, currencies: list[str], cfg: dict,
               now: int | None = None, check_age: bool = True) -> dict:
    out = {
        "status": "DATI_ASSENTI", "reason": None,
        "source": feed.source if feed else None,
        "fetched_at": iso(feed.fetched_at) if feed and feed.fetched_at is not None else None,
        "max_age_min": cfg["max_age_min"],
        "currencies_required": sorted(c.upper() for c in currencies),
        "currencies_covered": sorted(feed.currencies) if feed else [],
        "block_window_min": [-cfg["block_before_min"], cfg["block_after_min"]],
        "next_event": None, "blocking_event": None, "upcoming": [],
    }
    if not currencies:
        out["reason"] = "VALUTE_STRUMENTO_NON_CONFIGURATE"
        return out
    if feed is None:
        out["reason"] = "FEED_ASSENTE"
        return out
    if check_age:
        if feed.fetched_at is None:
            out["reason"] = "FRESCHEZZA_SCONOSCIUTA"
            return out
        if (now if now is not None else t) - feed.fetched_at > cfg["max_age_min"] * MIN:
            out["reason"] = "FEED_SCADUTO"
            return out
    if not set(out["currencies_required"]) <= set(feed.currencies):
        out["reason"] = "VALUTA_NON_COPERTA"
        return out
    if not bool(feed.covers(t - cfg["block_after_min"] * MIN, t + cfg["lookahead_hours"] * HOUR)[0]):
        out["reason"] = "FINESTRA_NON_COPERTA"
        return out
    ev = _relevant(feed, currencies, cfg)
    times = ev["time_ns"].to_numpy()
    row = lambda i: {"time": iso(times[i]), "currency": ev["currency"].iloc[i], "impact": ev["impact"].iloc[i],
                     "title": ev["title"].iloc[i]}
    nxt = int(np.searchsorted(times, t, "left"))
    if nxt < times.size:
        out["next_event"] = row(nxt)
        out["upcoming"] = [row(i) for i in range(nxt, min(nxt + 5, times.size))]
    lo = int(np.searchsorted(times, t - cfg["block_after_min"] * MIN, "left"))
    hi = int(np.searchsorted(times, t + cfg["block_before_min"] * MIN, "right"))
    if hi > lo:
        out["status"], out["blocking_event"] = "BLOCCATO_NEWS", row(lo)
    else:
        out["status"] = "VERIFICATO_OK"
    return out


def news_codes(feed: CalendarFeed | None, t: np.ndarray, currencies: list[str], cfg: dict) -> np.ndarray:
    """Versione vettoriale per il backtest (senza controllo di freschezza: il file è storico)."""
    codes = np.full(t.size, ABSENT, dtype="int8")
    if feed is None or not currencies or not {c.upper() for c in currencies} <= set(feed.currencies):
        return codes
    covered = feed.covers(t - cfg["block_after_min"] * MIN, t + cfg["lookahead_hours"] * HOUR)
    times = _relevant(feed, currencies, cfg)["time_ns"].to_numpy()
    lo = np.searchsorted(times, t - cfg["block_after_min"] * MIN, "left")
    hi = np.searchsorted(times, t + cfg["block_before_min"] * MIN, "right")
    codes[covered] = np.where(hi[covered] > lo[covered], BLOCKED, OK)
    return codes
