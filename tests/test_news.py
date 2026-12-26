"""Test di M3: connettore Forex Factory, cache, servizio calendario e filtro news nel live (senza rete)."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np

from connectors.calendar import CalendarError, ForexFactorySource, load_archive
from connectors.calendar.forexfactory import parse
from engine.config import load_config
from engine.news_filter import ABSENT, BLOCKED, OK, news_codes, news_state
from engine.tfdata import NS, to_ns
from normalizers.calendar import merge_windows
from server.calendar_service import CalendarService, CsvSource
from server.service import LiveService
from tests.test_live import STEP, FakeSource
from tests.helpers import synth_5m

MIN = 60 * NS
NEWS = load_config()["news"]

# stesso formato del file reale (verificato il 2026-12-25)
WEEK = [
    {"title": "Private Sector Credit m/m", "country": "AUD", "date": "2026-12-20T19:30:00-05:00", "impact": "Low", "forecast": "0.4%", "previous": "0.4%"},
    {"title": "Core PCE Price Index m/m", "country": "USD", "date": "2026-12-23T08:30:00-05:00", "impact": "High", "forecast": "", "previous": ""},
    {"title": "Final GDP q/q", "country": "USD", "date": "2026-12-23T08:30:00-05:00", "impact": "High", "forecast": "", "previous": ""},
    {"title": "BOJ Gov Ueda Speaks", "country": "JPY", "date": "2026-12-23T22:44:00-05:00", "impact": "High", "forecast": "", "previous": ""},
    {"title": "Bank Holiday", "country": "USD", "date": "2026-12-25T08:00:00-05:00", "impact": "Holiday", "forecast": "", "previous": ""},
]
PCE = to_ns("2026-12-23T13:30:00Z")


def _state(feed, t, cur=("EUR", "USD"), **kw):
    s = news_state(feed, t, list(cur), NEWS, **kw)
    return s["status"], s["reason"]


def test_forexfactory_parse_times_impact_and_week():
    feed = parse(WEEK, fetched_at=PCE)
    ev = feed.events
    assert int(ev.loc[ev["title"].str.startswith("Core PCE"), "time_ns"].iloc[0]) == PCE     # 08:30 -05:00 = 13:30 UTC
    assert list(ev["impact"]) == ["LOW", "HIGH", "HIGH", "HIGH", "HOLIDAY"]
    # settimana da domenica 00:00 a domenica 00:00 di New York (inverno: UTC-5)
    assert feed.coverage_start == to_ns("2026-12-20T05:00:00Z") and feed.coverage_end == to_ns("2026-12-27T05:00:00Z")
    assert {"USD", "EUR", "GBP", "CHF"} <= feed.currencies, "valute coperte dichiarate, non dedotte dagli eventi presenti"
    assert _state(feed, PCE - 31 * MIN, now=PCE) == ("VERIFICATO_OK", None)
    assert _state(feed, PCE - 30 * MIN, now=PCE)[0] == "BLOCCATO_NEWS"
    assert _state(feed, PCE + 30 * MIN, now=PCE)[0] == "BLOCCATO_NEWS"
    assert _state(feed, PCE + 31 * MIN, now=PCE)[0] == "VERIFICATO_OK"
    assert _state(feed, to_ns("2026-12-25T13:00:00Z"), now=PCE)[0] == "VERIFICATO_OK", "la festività non blocca"
    assert _state(feed, to_ns("2026-12-24T03:44:00Z"), now=PCE)[0] == "VERIFICATO_OK", "news JPY: non riguarda EUR/USD"
    assert _state(feed, to_ns("2026-12-24T03:44:00Z"), cur=("USD", "JPY"), now=PCE)[0] == "BLOCCATO_NEWS"
    up = news_state(feed, PCE - 3 * 60 * MIN, ["EUR", "USD"], NEWS, now=PCE)["upcoming"]
    assert [e["title"] for e in up] == ["Core PCE Price Index m/m", "Final GDP q/q"]


def test_forexfactory_parse_is_strict_and_unknown_impact_blocks():
    for bad in ([], {"error": "x"}, [{"title": "x", "country": "USD", "impact": "High"}],
                [{"title": "x", "country": "USD", "date": "non una data", "impact": "High"}],
                WEEK + [{"title": "x", "date": "2026-12-23T08:30:00-05:00", "impact": "High"}]):
        try:
            parse(bad, None)
            raise AssertionError(f"doveva essere rifiutato: {str(bad)[:60]}")
        except CalendarError:
            pass
    odd = parse([{"title": "Evento strano", "country": "USD", "date": "2026-12-23T08:30:00-05:00", "impact": "Critical"}], PCE)
    assert _state(odd, PCE, now=PCE)[0] == "BLOCCATO_NEWS", "impatto sconosciuto = trattato come alto"


def test_old_week_file_never_gives_ok():
    feed = parse(WEEK, fetched_at=to_ns("2026-12-30T10:00:00Z"))       # scaricato ora, ma contiene la settimana scorsa
    t = to_ns("2026-12-30T10:00:00Z")
    assert _state(feed, t, now=t) == ("DATI_ASSENTI", "FINESTRA_NON_COPERTA")
    edge = to_ns("2026-12-27T04:00:00Z")                               # manca un'ora alla fine della copertura
    assert _state(feed, edge, now=edge) == ("DATI_ASSENTI", "FINESTRA_NON_COPERTA")


class _Web:
    def __init__(self, body):
        self.body, self.calls = body, 0

    def __call__(self, url):
        self.calls += 1
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


def test_source_uses_cache_and_rejects_html():
    with tempfile.TemporaryDirectory() as tmp:
        clock = [PCE]
        web = _Web(json.dumps(WEEK).encode())
        src = ForexFactorySource({"refresh_min": 30}, cache_dir=Path(tmp), getter=web, clock=lambda: clock[0])
        assert src.load().fetched_at == PCE and web.calls == 1
        clock[0] += 29 * MIN
        assert src.load().fetched_at == PCE and web.calls == 1, "entro refresh_min nessuna nuova richiesta"
        clock[0] += 2 * MIN
        assert src.load().fetched_at == clock[0] and web.calls == 2
        assert (Path(tmp) / "archive" / "forexfactory_2026-12-20.json").exists(), "la settimana viene archiviata"
        good = clock[0]
        clock[0] += 31 * MIN
        web.body = b"<!DOCTYPE html><html>Request Denied</html>"
        try:
            src.load()
            raise AssertionError("una pagina HTML non è un calendario")
        except CalendarError:
            pass
        assert src._read_cache().fetched_at == good, "la copia buona su disco resta intatta"
        # un nuovo avvio riparte dalla copia su disco, senza richieste se è recente
        web2 = _Web(json.dumps(WEEK).encode())
        again = ForexFactorySource({"refresh_min": 30}, cache_dir=Path(tmp), getter=web2, clock=lambda: good + 5 * MIN)
        assert again.load().fetched_at == good and web2.calls == 0


def test_service_expires_spaces_retries_and_falls_back():
    with tempfile.TemporaryDirectory() as tmp:
        clock = [PCE - 120 * MIN]
        now = lambda: clock[0]
        web = _Web(json.dumps(WEEK).encode())
        ff = ForexFactorySource({"refresh_min": 30}, cache_dir=Path(tmp), getter=web, clock=now)
        manual = Path(tmp) / "manuale.csv"
        svc = CalendarService(NEWS, sources=[ff, CsvSource({"name": "manuale", "path": str(manual)})], clock=now)
        svc.refresh_if_due()
        assert svc.best().source == "forexfactory" and _state(svc.best(), clock[0], now=clock[0])[0] == "VERIFICATO_OK"

        web.body = OSError("rete assente")
        calls = web.calls
        for _ in range(12):                                             # 12 controlli in un'ora di rete assente
            clock[0] += 5 * MIN
            svc.refresh_if_due()
        assert web.calls - calls <= 4, "dopo un errore i tentativi sono distanziati"
        st = svc.status()["sources"][0]
        assert st["error"] and st["available"], "resta il calendario vecchio, con l'errore visibile"
        assert _state(svc.best(), clock[0], now=clock[0])[0] == "VERIFICATO_OK", "entro max_age il calendario vale ancora"

        clock[0] = PCE + 200 * MIN                                      # oltre 4 ore dall'ultimo scarico riuscito
        svc.refresh_if_due()
        assert _state(svc.best(), clock[0], now=clock[0]) == ("DATI_ASSENTI", "FEED_SCADUTO")

        # la fonte di riserva (CSV salvato adesso) subentra finché è fresca
        manual.write_text("datetime_utc,currency,impact,title\n2026-12-23T13:30:00Z,USD,HIGH,Core PCE\n"
                          "2026-12-24T20:00:00Z,EUR,LOW,Altro\n", encoding="utf-8")
        import os
        os.utime(manual, ns=(clock[0], clock[0]))
        clock[0] += 11 * MIN
        svc.refresh_if_due()
        assert svc.best().source == "manuale"
        assert _state(svc.best(), clock[0], now=clock[0])[0] == "VERIFICATO_OK"

        web.body = json.dumps(WEEK).encode()                            # la rete torna: la prima fonte riprende il posto
        clock[0] += 11 * MIN
        svc.refresh_if_due()
        assert svc.best().source == "forexfactory"


def test_archive_keeps_gaps_between_weeks():
    assert merge_windows([(0, 10), (10, 20), (30, 40)]) == [(0, 20), (30, 40)]
    with tempfile.TemporaryDirectory() as tmp:
        later = [{**e, "date": e["date"].replace("2026-12-2", "2027-01-0")} for e in WEEK[1:2]]   # 3 gennaio 2027
        for name, ev in (("forexfactory_2026-12-20.json", WEEK), ("forexfactory_2027-01-03.json", later)):
            (Path(tmp) / name).write_text(json.dumps({"fetched_at_ns": 1, "events": ev}), encoding="utf-8")
        feed = load_archive(tmp)
        assert len(feed.windows) == 2 and feed.fetched_at is None
        t = np.array([PCE, PCE - 3 * 60 * MIN, to_ns("2026-12-30T12:00:00Z"), to_ns("2027-01-03T13:30:00Z")], dtype="int64")
        assert list(news_codes(feed, t, ["EUR", "USD"], NEWS)) == [BLOCKED, OK, ABSENT, BLOCKED]
        assert _state(feed, to_ns("2026-12-30T12:00:00Z"), check_age=False) == ("DATI_ASSENTI", "FINESTRA_NON_COPERTA")


def test_live_service_blocks_on_news_and_marks_chart():
    df = synth_5m(days=30, start="2026-11-24 22:00")
    ts = df.index.as_unit("ns").asi8
    k = int(np.searchsorted(ts, PCE - 10 * MIN))                        # dieci minuti prima della news
    assert ts[k] < PCE + 30 * MIN, "i dati sintetici devono coprire l'istante della news"
    src = FakeSource(df, ts[k] + STEP + NS)
    svc = LiveService(src, ["EURUSD"], static_calendar=parse(WEEK, None))
    svc.refresh("EURUSD")
    snap = svc.snapshot("EURUSD")
    assert snap["news_status"] == "BLOCCATO_NEWS" and snap["news"]["blocking_event"]["title"].startswith("Core PCE")
    assert snap["verdict"]["state"] == "NO_TRADE" and "NEWS_BLOCCATO_NEWS" in snap["verdict"]["reasons"]
    assert svc.chart("EURUSD", "5m", 300)["news"] == [], "la news non è ancora uscita: nessun segno sul grafico"

    src.now = PCE + 3 * 60 * MIN                                        # tre ore dopo
    svc.refresh("EURUSD")
    snap = svc.snapshot("EURUSD")
    assert snap["news_status"] == "VERIFICATO_OK" and snap["news"]["source"] == "forexfactory"
    marks = svc.chart("EURUSD", "5m", 300)["news"]
    assert [m["time"] for m in marks] == [PCE // NS] and marks[0]["currency"] == "USD", "due news insieme: un solo segno"
    assert marks[0]["title"] == "Core PCE Price Index m/m · Final GDP q/q"
    # senza calendario si torna a DATI_ASSENTI: mai un via libera implicito
    none = LiveService(src, ["EURUSD"])
    none.refresh("EURUSD")
    assert none.snapshot("EURUSD")["news_status"] == "DATI_ASSENTI"
