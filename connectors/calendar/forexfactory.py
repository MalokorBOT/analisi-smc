"""Calendario economico settimanale di Forex Factory (file JSON pubblico).

Formato verificato il 2026-12-25: lista di oggetti con title, country (codice valuta), date
(ISO con fuso, es. 2026-12-23T08:30:00-05:00), impact (High / Medium / Low / Holiday), forecast, previous.
Il file copre la settimana in corso, da domenica a sabato in orario di New York.

Regole di prudenza:
- una riga che non si riesce a leggere rende invalido tutto il file (un evento perso sarebbe un via libera implicito);
- un impatto sconosciuto vale come HIGH;
- la copertura dichiarata è la settimana degli eventi contenuti, non quella del momento dello scarico:
  un file vecchio non copre l'istante attuale e lo stato resta DATI_ASSENTI;
- il sito limita le richieste: il file si scarica al massimo ogni `refresh_min` e si tiene su disco.
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

import pandas as pd

from engine.config import ROOT
from normalizers.calendar import CalendarFeed, empty_events, merge_windows, normalize_events

URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
COVERS = ("USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNY")
IMPACT = {"high": "HIGH", "medium": "MEDIUM", "low": "LOW", "holiday": "HOLIDAY"}
NY = "America/New_York"
MIN_NS = 60_000_000_000


class CalendarError(RuntimeError):
    pass


def _week_window(times_utc: pd.DatetimeIndex) -> tuple[int, int]:
    """Settimana domenica 00:00 -> domenica 00:00 (New York) che contiene tutti gli eventi."""
    local = times_utc.tz_convert(NY)
    first, last = local.min(), local.max()
    start = (first - pd.Timedelta(days=(first.weekday() + 1) % 7)).normalize()
    end = start + pd.DateOffset(days=7)
    while last >= end:                      # file con più settimane: copertura fino alla fine dell'ultima
        end = end + pd.DateOffset(days=7)
    return int(start.tz_convert("UTC").as_unit("ns").value), int(end.tz_convert("UTC").as_unit("ns").value)


def parse(raw, fetched_at: int | None, source: str = "forexfactory", covers=COVERS) -> CalendarFeed:
    """Da lista grezza a CalendarFeed. Solleva CalendarError se il contenuto non è affidabile."""
    if not isinstance(raw, list) or not raw:
        raise CalendarError("il calendario è vuoto o non è una lista di eventi")
    rows = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict) or not e.get("date") or not e.get("country") or "impact" not in e:
            raise CalendarError(f"evento {i} incompleto: {str(e)[:80]}")
        t = pd.to_datetime(e["date"], utc=True, errors="coerce")
        if pd.isna(t):
            raise CalendarError(f"evento {i} con data illeggibile: {e['date']!r}")
        impact = IMPACT.get(str(e["impact"]).strip().lower(), "HIGH")
        rows.append((t, str(e["country"]).strip().upper(), impact, str(e.get("title", "")).strip()))
    df = pd.DataFrame(rows, columns=["time", "currency", "impact", "title"])
    ev = normalize_events(df)
    start, end = _week_window(pd.DatetimeIndex(df["time"]))
    return CalendarFeed(source, ev, fetched_at, start, end, {c.upper() for c in covers}, [(start, end)])


def http_get(url: str, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (calendar-client)", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise CalendarError(f"risposta HTTP {r.status}")
        return r.read()


class ForexFactorySource:
    """Scarica, valida, tiene in cache su disco e archivia le settimane viste."""
    name = "forexfactory"

    def __init__(self, cfg: dict | None = None, cache_dir: Path | None = None, getter=http_get, clock=time.time_ns):
        cfg = cfg or {}
        self.url = cfg.get("url", URL)
        self.covers = tuple(cfg.get("covers", COVERS))
        self.refresh_ns = int(cfg.get("refresh_min", 30)) * MIN_NS
        self.dir = Path(cache_dir) if cache_dir else ROOT / "data" / "calendar"
        self.cache = self.dir / "forexfactory_thisweek.json"
        self.getter, self.clock = getter, clock

    def _read_cache(self) -> CalendarFeed | None:
        if not self.cache.exists():
            return None
        try:
            box = json.loads(self.cache.read_text(encoding="utf-8"))
            return parse(box["events"], int(box["fetched_at_ns"]), self.name, self.covers)
        except Exception:
            return None                       # cache rovinata: si riscarica

    def load(self) -> CalendarFeed:
        """Feed aggiornato. Se la copia su disco è abbastanza recente non fa nessuna richiesta."""
        cached = self._read_cache()
        now = int(self.clock())
        if cached is not None and 0 <= now - cached.fetched_at < self.refresh_ns:
            return cached
        body = self.getter(self.url)
        text = body.decode("utf-8", "replace").lstrip()
        if not text.startswith("["):          # oltre il limite di richieste il sito risponde con una pagina HTML
            raise CalendarError("risposta non JSON (probabile limite di richieste del sito)")
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as e:
            raise CalendarError(f"JSON non valido: {e}") from e
        feed = parse(raw, now, self.name, self.covers)
        self.dir.mkdir(parents=True, exist_ok=True)
        box = json.dumps({"fetched_at_ns": now, "url": self.url, "events": raw}, ensure_ascii=False)
        self.cache.write_text(box, encoding="utf-8")
        week = pd.Timestamp(feed.coverage_start, unit="ns", tz="UTC").tz_convert(NY).strftime("%Y-%m-%d")
        (self.dir / "archive").mkdir(exist_ok=True)
        (self.dir / "archive" / f"forexfactory_{week}.json").write_text(box, encoding="utf-8")
        return feed


def load_archive(directory: str | Path, covers=COVERS) -> CalendarFeed:
    """Tutte le settimane archiviate come un solo calendario storico (freschezza non applicabile)."""
    directory = Path(directory)
    frames, windows = [], []
    for p in sorted(directory.glob("forexfactory_*.json")):
        feed = parse(json.loads(p.read_text(encoding="utf-8"))["events"], None, "archive", covers)
        frames.append(feed.events)
        windows.append((feed.coverage_start, feed.coverage_end))
    if not frames:
        return CalendarFeed("forexfactory (archivio)", empty_events(), None, 0, 0, set(), [(0, 0)])
    ev = pd.concat(frames, ignore_index=True).drop_duplicates().sort_values("time_ns").reset_index(drop=True)
    windows = merge_windows(windows)
    return CalendarFeed("forexfactory (archivio)", ev, None, windows[0][0], windows[-1][1],
                        {c.upper() for c in covers}, windows)
