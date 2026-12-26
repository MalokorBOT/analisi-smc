"""Calendario news per il live: più fonti in ordine, cache, tentativi distanziati e stato leggibile.

Non decide nulla sul trading: consegna al motore il calendario migliore disponibile e dice quanto è vecchio.
È il motore (engine/news_filter.py) a stabilire VERIFICATO_OK / BLOCCATO_NEWS / DATI_ASSENTI.

  python -m server.calendar_service          # scarica (rispettando la cache) e mostra stato e prossime news
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path

from connectors.calendar import CalendarCSV, ForexFactorySource
from engine.config import ROOT, load_config, load_instruments
from engine.news_filter import news_state
from engine.tfdata import iso
from normalizers.calendar import CalendarFeed

MIN_NS = 60_000_000_000


class CsvSource:
    """CSV compilato a mano. La freschezza è la data di salvataggio del file: scade come ogni altra fonte."""

    def __init__(self, cfg: dict):
        self.name = cfg.get("name", "csv")
        p = Path(cfg["path"])
        self.path = p if p.is_absolute() else ROOT / p
        self.covers = cfg.get("covers")

    def load(self) -> CalendarFeed | None:
        if not self.path.exists():
            return None                                    # fonte facoltativa non configurata
        feed = CalendarCSV(str(self.path), self.covers).fetch()
        feed.fetched_at = int(self.path.stat().st_mtime_ns)
        feed.source = self.name
        return feed


def make_sources(news_cfg: dict, clock=time.time_ns) -> list:
    out = []
    for s in news_cfg.get("sources", []):
        if s["connector"] == "forexfactory_json":
            out.append(ForexFactorySource({**s, "refresh_min": news_cfg["refresh_min"]}, clock=clock))
        elif s["connector"] == "csv":
            out.append(CsvSource(s))
        else:
            raise KeyError(f"Connettore calendario sconosciuto: {s['connector']}")
    return out


@dataclass
class _Slot:
    source: object
    feed: CalendarFeed | None = None
    error: str | None = None
    tried_at: int = 0


class CalendarService:
    def __init__(self, news_cfg: dict, sources: list | None = None, clock=time.time_ns):
        self.cfg, self.clock = news_cfg, clock
        self.slots = [_Slot(s) for s in (sources if sources is not None else make_sources(news_cfg, clock))]

    def refresh_if_due(self) -> None:
        """Riprova ogni fonte quando il suo calendario è da rinnovare; dopo un errore aspetta prima di ritentare."""
        now = int(self.clock())
        refresh, retry = self.cfg["refresh_min"] * MIN_NS, self.cfg["retry_after_error_min"] * MIN_NS
        for slot in self.slots:
            age = None if slot.feed is None or slot.feed.fetched_at is None else now - slot.feed.fetched_at
            due = age is None or age >= refresh
            if not due or (slot.tried_at and now - slot.tried_at < (retry if slot.error else min(refresh, retry))):
                continue
            slot.tried_at = now
            try:
                feed = slot.source.load()
                if feed is not None:
                    slot.feed = feed
                slot.error = None
            except Exception as e:                         # la fonte cade: resta il calendario vecchio, che scadrà
                first = slot.error is None
                slot.error = f"{type(e).__name__}: {e}"
                if first:
                    print(f"[calendario:{slot.source.name}] {slot.error}", file=sys.stderr, flush=True)

    def _age(self, feed: CalendarFeed, now: int) -> int | None:
        return None if feed.fetched_at is None else now - feed.fetched_at

    def best(self) -> CalendarFeed | None:
        """Prima fonte, nell'ordine configurato, con un calendario non scaduto; altrimenti il meno vecchio."""
        now, limit = int(self.clock()), self.cfg["max_age_min"] * MIN_NS
        feeds = [s.feed for s in self.slots if s.feed is not None and s.feed.fetched_at is not None]
        for f in feeds:
            if 0 <= now - f.fetched_at <= limit:
                return f
        return max(feeds, key=lambda f: f.fetched_at) if feeds else None

    def status(self) -> dict:
        now = int(self.clock())
        best = self.best()
        return {"active_source": best.source if best else None, "sources": [{
            "name": s.source.name, "available": s.feed is not None, "error": s.error,
            "fetched_at": iso(s.feed.fetched_at) if s.feed and s.feed.fetched_at else None,
            "age_min": None if s.feed is None or s.feed.fetched_at is None else round((now - s.feed.fetched_at) / MIN_NS, 1),
            "events": int(len(s.feed.events)) if s.feed else 0,
            "coverage": [iso(s.feed.coverage_start), iso(s.feed.coverage_end)] if s.feed else None,
        } for s in self.slots]}


def main() -> int:
    cfg = load_config()
    svc = CalendarService(cfg["news"])
    svc.refresh_if_due()
    st = svc.status()
    print(f"Fonte attiva: {st['active_source']}")
    for s in st["sources"]:
        print(f"  {s['name']}: disponibile={s['available']} eventi={s['events']} età_min={s['age_min']} "
              f"copertura={s['coverage']} errore={s['error']}")
    now = time.time_ns()
    for symbol, inst in load_instruments().items():
        n = news_state(svc.best(), now, inst.get("currencies", []), cfg["news"], now=now)
        nxt = n["next_event"]
        print(f"{symbol}: {n['status']}" + (f" ({n['reason']})" if n["reason"] else "")
              + (f" | prossima: {nxt['time']} {nxt['currency']} {nxt['title']}" if nxt else " | nessuna news ad alto impatto in arrivo"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
