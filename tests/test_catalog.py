"""Elenco degli strumenti letto da MetaTrader 5: classi, valute delle news, scelta dalla pagina, misure sulle candele."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import types
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pandas as pd

from connectors.live.mt5_catalog import build_catalog, classify, default_followed, news_currencies
from connectors.live.mt5_terminal import MT5Source
from engine.config import ROOT, load_config, load_instruments
from engine.tfdata import NS
from normalizers.quality import in_quiet_hours, measure_quiet_hours, missing_cumulative, quiet_intervals
from normalizers.sessions import ny_wall_ns, wall_hour
from server.app import make_handler
from server.publisher import file_key
from server.service import LiveService, load_followed
from tests.helpers import synth_5m
from tests.test_live import FakeSource

STEP = 300 * NS
GROUPS = load_config()["catalog"]["groups"]


def _info(name, path, base, profit, point=0.00001, calc=0, visible=False, description=""):
    return types.SimpleNamespace(name=name, path=path, currency_base=base, currency_profit=profit, point=point,
                                 trade_calc_mode=calc, visible=visible, description=description)


TERMINAL = [
    _info("EURUSD", "Forex\\EURUSD", "EUR", "USD", visible=True, description="Euro vs US Dollar"),
    _info("USDCNH", "Forex\\USDCNH", "USD", "CNH"),
    _info("USTEC", "Indexes\\USTEC", "USD", "USD", point=0.01, calc=2, description="US Tech 100 Index"),
    _info("DE40", "Indexes\\DE40", "USD", "EUR", point=0.01, calc=2),
    _info("XAUEUR", "Metals\\XAUEUR", "XAU", "EUR", point=0.01),
    _info("COPPER", "Metals\\COPPER", "USD", "USD", point=0.01, calc=4),
    _info("AAPL", "Nasdaq\\Stock\\AAPL", "USD", "USD", point=0.01, calc=32),
    _info("QQQ", "Nasdaq\\ETF\\QQQ", "USD", "USD", point=0.01, calc=32),
]


def test_catalog_keeps_the_terminal_names_and_only_the_three_classes():
    cat = build_catalog(TERMINAL, GROUPS, load_instruments())
    assert list(cat) == ["EURUSD", "USDCNH", "DE40", "USTEC", "COPPER", "XAUEUR"], "cambi, poi indici, poi materie prime"
    assert [v["type"] for v in cat.values()] == ["FX", "FX", "INDEX_CFD", "INDEX_CFD", "COMMODITY", "COMMODITY"]
    assert cat["USTEC"]["point"] == 0.01 and cat["USTEC"]["description"] == "US Tech 100 Index"
    # ciò che il terminale non dice arriva dai file del progetto, agganciato al nome MT5 (NAS100 -> USTEC)
    assert cat["USTEC"]["quiet_hours_ny"] == load_instruments()["NAS100"]["quiet_hours_ny"]
    assert "spread_typical" not in cat["USTEC"] and "mt5_symbol" not in cat["USTEC"], "lo spread si misura sul terminale"
    assert "quiet_hours_ny" not in cat["DE40"], "strumento sconosciuto al progetto: le pause si misurano"


def test_catalog_classifies_other_brokers_groups_and_leaves_out_the_rest():
    cases = [
        (_info("EURUSD.r", "Forex\\Majors\\EURUSD.r", "EUR", "USD"), "FX"),
        (_info("GBPJPYm", "FX Minors\\GBPJPYm", "GBP", "JPY"), "FX"),
        (_info("EURUSD", "", "EUR", "USD"), "FX"),                       # nessun gruppo: due valute vere
        (_info("GER40.cash", "CFD\\Indices\\GER40.cash", "EUR", "EUR", calc=2), "INDEX_CFD"),
        (_info("XAUUSD", "Forex\\XAUUSD", "XAU", "USD"), "COMMODITY"),     # l'oro conta come materia prima ovunque sia
        (_info("USOIL", "Energies\\USOIL", "USD", "USD", calc=4), "COMMODITY"),
        (_info("WHEAT", "Commodities\\Agriculture\\WHEAT", "USD", "USD", calc=4), "COMMODITY"),
        (_info("BTCUSD", "Crypto\\BTCUSD", "BTC", "USD"), None),
        (_info("BTCUSD", "", "BTC", "USD"), None),                       # senza gruppo: BTC non è una valuta vera
        (_info("TSLA", "Shares\\US\\TSLA", "USD", "USD", calc=32), None),
        (_info("US10Y", "Bonds\\US10Y", "USD", "USD", calc=2), None),
        (_info("XYZ", "Altro\\XYZ", "USD", "USD", calc=2), None),
    ]
    for info, expected in cases:
        assert classify(info, GROUPS) == expected, (info.name, info.path, classify(info, GROUPS))
    # chi installa può far entrare un simbolo che le regole lasciano fuori, e correggere i valori
    local = {"XYZ": {"type": "INDEX_CFD", "currencies": ["USD"], "spread_typical": 2.0}}
    cat = build_catalog([c[0] for c in cases], GROUPS, {}, local)
    assert cat["XYZ"]["type"] == "INDEX_CFD" and cat["XYZ"]["spread_typical"] == 2.0 and "TSLA" not in cat


def test_news_currencies_follow_what_moves_the_instrument():
    cur = lambda i: news_currencies(i, classify(i, GROUPS))
    assert cur(TERMINAL[0]) == ["EUR", "USD"]
    assert cur(TERMINAL[1]) == ["USD", "CNY"], "CNH è lo yuan fuori dalla Cina: le news sono quelle del CNY"
    assert cur(TERMINAL[3]) == ["EUR"], "un indice segue la valuta in cui è quotato, non quella del margine"
    assert cur(TERMINAL[4]) == ["EUR", "USD"], "l'oro in euro risente anche del dollaro"
    assert cur(TERMINAL[5]) == ["USD"]


def test_first_start_follows_known_names_then_market_watch_then_first_pairs():
    cat = build_catalog(TERMINAL, GROUPS, load_instruments())
    assert default_followed(cat, load_instruments(), 12) == ["EURUSD", "USTEC"], "i nomi del progetto che il terminale ha"
    assert default_followed(cat, load_instruments(), 1) == ["EURUSD"]
    other = build_catalog([_info("EURUSD.r", "Forex\\EURUSD.r", "EUR", "USD"),
                           _info("GBPUSD.r", "Forex\\GBPUSD.r", "GBP", "USD", visible=True)], GROUPS, load_instruments())
    assert default_followed(other, load_instruments(), 12) == ["GBPUSD.r"], "altro broker: ciò che è nel Market Watch"
    for v in other.values():
        v["watched"] = False
    assert default_followed(other, load_instruments(), 12) == ["EURUSD.r", "GBPUSD.r"]


def test_mt5_source_serves_catalog_symbols_by_their_own_name():
    asked = []
    rates = np.zeros(3, dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"),
                               ("tick_volume", "i8"), ("spread", "i4")])
    rates["time"] = [1_704_888_000, 1_704_888_300, 1_704_888_600]
    rates["spread"] = 150
    mt5 = types.SimpleNamespace(
        TIMEFRAME_M5=5, initialize=lambda: True, shutdown=lambda: None, last_error=lambda: (1, "ok"),
        terminal_info=lambda: types.SimpleNamespace(connected=True), symbols_get=lambda: TERMINAL,
        symbol_select=lambda name, on: asked.append(name) or name in [i.name for i in TERMINAL],
        copy_rates_from_pos=lambda name, tf, pos, n: rates, symbol_info_tick=lambda name: None)
    src = MT5Source({"source_tz": "NY+7"}, load_instruments(), module=mt5)
    cat = src.load_catalog(GROUPS)
    assert "USTEC" in cat and "NAS100" not in cat and src.instruments is cat
    raw = src.fetch("USTEC", 3)
    assert asked == ["USTEC"] and abs(raw["spread"].iloc[0] - 1.5) < 1e-9, "spread in punti per il point del terminale"
    assert src.meta("USTEC")["feed_id"] == "mt5:USTEC"


def _catalog_service(tmp: Path | None = None, limit: int = 3, spread=None):
    df = synth_5m(days=30)
    if spread is not None:
        df["spread"] = spread
    ts = df.index.as_unit("ns").asi8
    cfg = load_config({"live": {"max_followed": limit}})
    inst = {name: {"type": "FX", "currencies": ["EUR", "USD"], "point": 0.00001, "description": name}
            for name in ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD")}
    path = None if tmp is None else Path(tmp) / "data" / "seguiti.json"
    svc = LiveService(FakeSource(df, ts[-200] + 120 * NS), ["EURUSD"], cfg, instruments=inst, catalog=True, followed_path=path)
    return svc, path


def test_followed_list_is_changed_from_the_page_and_remembered():
    with tempfile.TemporaryDirectory() as tmp:
        svc, path = _catalog_service(tmp)
        cat = svc.catalog()
        assert cat["editable"] and cat["max_followed"] == 3 and [s["name"] for s in cat["symbols"] if s["followed"]] == ["EURUSD"]
        assert svc.follow("GBPUSD") == ["EURUSD", "GBPUSD"] and svc.follow("GBPUSD") == ["EURUSD", "GBPUSD"], "due volte: nessun doppione"
        assert load_followed(path) == ["EURUSD", "GBPUSD"]
        svc.refresh_all()
        st = svc.status()
        assert list(st["symbols"]) == ["EURUSD", "GBPUSD"] and st["symbols"]["GBPUSD"]["ready"] and st["catalog"] is True
        svc.follow("USDJPY")
        for bad, kind, words in (("XAUUSD", ValueError, "togline uno"), ("PIPPO", KeyError, "non presente nel terminale")):
            try:
                svc.follow(bad)
                raise AssertionError(f"{bad}: doveva essere rifiutato")
            except kind as e:
                assert words in str(e), str(e)
        assert svc.unfollow("EURUSD") == ["GBPUSD", "USDJPY"] and "EURUSD" not in svc.status()["symbols"]
        assert svc.refresh("EURUSD") is False, "uno strumento tolto non si analizza più"
        try:
            svc.snapshot("EURUSD")
            raise AssertionError("lo snapshot di uno strumento tolto non deve esistere")
        except KeyError:
            pass
        svc.unfollow("USDJPY")
        try:
            svc.unfollow("GBPUSD")
            raise AssertionError("l'ultimo strumento non si può togliere")
        except ValueError as e:
            assert "almeno uno" in str(e)
        assert load_followed(path) == ["GBPUSD"] and load_followed(Path(tmp) / "manca.json") == []
    # elenco fisso (replay, file del progetto): la pagina non può cambiarlo
    fixed = LiveService(FakeSource(synth_5m(days=5), 0), ["EURUSD"])
    assert fixed.catalog()["editable"] is False and fixed.status()["catalog"] is False
    try:
        fixed.follow("GBPUSD")
        raise AssertionError("con l'elenco fisso non si aggiunge nulla")
    except ValueError:
        pass


def test_new_instrument_history_is_prepared_aside_and_nothing_is_read_meanwhile():
    svc, _ = _catalog_service()
    go, calls, reads = threading.Event(), [], []
    fetch = svc.source.fetch
    svc.source.fetch = lambda symbol, n: reads.append(symbol) or fetch(symbol, n)

    def warm_up(symbol, bars, daily_bars):               # la fonte vera qui fa scaricare lo storico al terminale
        calls.append((symbol, bars, daily_bars))
        assert go.wait(10)
    svc.source.warm_up = warm_up
    svc.refresh_all()
    svc.follow("GBPUSD")
    st = svc.status()["symbols"]
    assert st["GBPUSD"]["warming"] is True and st["GBPUSD"]["ready"] is False and st["EURUSD"]["warming"] is False
    before = len(reads)
    assert svc.refresh("GBPUSD") is False, "finché lo storico non c'è lo strumento non si analizza"
    svc.refresh_all()
    assert len(reads) == before, "mentre il terminale scarica non gli si chiede altro: metterebbe in coda e fermerebbe la pagina"
    assert svc.status()["symbols"]["EURUSD"]["ready"] and not svc.status()["symbols"]["GBPUSD"]["ready"]
    assert svc.snapshot("EURUSD")["symbol"] == "EURUSD", "l'analisi già fatta resta leggibile"
    go.set()
    for _ in range(100):
        if not svc.status()["symbols"]["GBPUSD"]["warming"]:
            break
        threading.Event().wait(0.05)
    svc.refresh_all()
    assert svc.status()["symbols"]["GBPUSD"]["ready"] is True
    cfg = svc.cfg["live"]
    assert calls == [("GBPUSD", cfg["lookback_bars"], cfg["daily_history_bars"])]
    # se la preparazione fallisce l'analisi parte lo stesso
    svc.source.warm_up = lambda *a: (_ for _ in ()).throw(RuntimeError("terminale occupato"))
    svc.follow("USDJPY")
    for _ in range(100):
        if not svc.status()["symbols"]["USDJPY"]["warming"]:
            break
        threading.Event().wait(0.05)
    svc.refresh_all()
    assert svc.status()["symbols"]["USDJPY"]["ready"] is True


def test_spread_and_pauses_are_measured_on_the_terminal_candles():
    n = len(synth_5m(days=30))
    spread = np.r_[np.full(n // 2, 0.00010), np.full(n // 4, 0.00030), np.full(n - n // 2 - n // 4, 0.00020)]
    svc, _ = _catalog_service(spread=spread)
    svc.refresh("EURUSD")
    snap = svc.snapshot("EURUSD")
    assert snap["instrument"]["spread_source"] == "MISURATO" and snap["schema_version"] == "1.5"
    seen = svc.states["EURUSD"].ctx.base.spread                       # le sole candele chiuse che il servizio ha analizzato
    assert abs(snap["instrument"]["spread_typical"] - float(np.percentile(seen, 75))) < 1e-9
    assert snap["instrument"]["spread_typical"] in (0.0002, 0.0003), "un valore tipico, non il minimo né una media"
    assert snap["market_state"]["spread_check"] == "OK" and snap["instrument"]["news_currencies"] == ["EUR", "USD"]
    assert "SPREAD_NON_VERIFICABILE" not in snap["verdict"]["reasons"]
    # un valore impostato da chi installa non viene sostituito dalla misura
    svc2, _ = _catalog_service(spread=spread)
    svc2.instruments["EURUSD"]["spread_typical"] = 0.5
    svc2.refresh("EURUSD")
    assert svc2.snapshot("EURUSD")["instrument"]["spread_typical"] == 0.5
    # nessuno spread nelle candele: il controllo non esiste, quindi niente via libera
    svc3, _ = _catalog_service()
    svc3.refresh("EURUSD")
    blind = svc3.snapshot("EURUSD")
    assert blind["market_state"]["spread_check"] == "NON_DISPONIBILE" and "SPREAD_NON_VERIFICABILE" in blind["verdict"]["reasons"]
    assert blind["verdict"]["state"] == "NO_TRADE" and all(s["state"] != "VALIDO" for s in blind["setups"])


def test_quiet_hours_accept_several_intervals_and_are_measured_from_history():
    assert quiet_intervals(None) == [] and quiet_intervals([16, 17]) == [(16.0, 17.0)]
    assert quiet_intervals([[0, 1.5], [10.5, 24]]) == [(0.0, 1.5), (10.5, 24.0)]
    df = synth_5m(days=40)
    ts = df.index.as_unit("ns").asi8
    hh = wall_hour(ny_wall_ns(ts))
    part = ts[~(((hh >= 16) & (hh < 18)) | ((hh >= 2) & (hh < 2.25)))]     # chiuso ogni giorno 16-18; 2:00-2:15 è troppo corto
    quiet = measure_quiet_hours(part, STEP)
    assert quiet == [[16.0, 18.0]], quiet
    inside = in_quiet_hours(part[:1] * 0 + pd.Timestamp("2024-02-07 16:30", tz="America/New_York").value, quiet)
    assert bool(inside[0]) and not bool(in_quiet_hours(pd.Timestamp("2024-02-07 12:00", tz="America/New_York").value, quiet)[0])
    # con la pausa misurata quelle ore non contano più come dati mancanti; senza, sì
    assert missing_cumulative(part, STEP, quiet)[-1] < missing_cumulative(part, STEP)[-1]
    # una chiusura di un solo giorno (festività) non diventa una pausa abituale
    holiday = ts[~((ts >= ts[6000]) & (ts < ts[6200]))]
    assert measure_quiet_hours(holiday, STEP) == measure_quiet_hours(ts, STEP)
    assert measure_quiet_hours(ts[-500:], STEP) == [], "con pochi giorni non si misura"


def test_page_can_follow_only_through_its_own_requests():
    svc, _ = _catalog_service()
    svc.refresh("EURUSD")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_port
    httpd.RequestHandlerClass = make_handler(svc, {}, port)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(path, method="GET", headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    try:
        code, cat = call("/api/catalog")
        assert code == 200 and cat["labels"]["COMMODITY"] == "Materie prime" and len(cat["symbols"]) == 4
        assert call("/api/follow?symbol=GBPUSD", "POST")[0] == 403, "senza l'intestazione della pagina non si cambia nulla"
        assert call("/api/follow?symbol=GBPUSD", "POST", {"X-SMC": "1", "Origin": "http://sito-estraneo.example"})[0] == 403
        assert call("/api/follow?symbol=GBPUSD", "GET")[0] == 404, "una semplice visita a un indirizzo non basta"
        code, body = call("/api/follow?symbol=GBPUSD", "POST", {"X-SMC": "1"})
        assert code == 200 and body["followed"] == ["EURUSD", "GBPUSD"]
        assert call("/api/follow?symbol=PIPPO", "POST", {"X-SMC": "1"})[0] == 404
        svc.follow("USDJPY")
        code, body = call("/api/follow?symbol=XAUUSD", "POST", {"X-SMC": "1"})
        assert code == 409 and "togline uno" in body["error"]
        code, body = call("/api/unfollow?symbol=EURUSD", "POST", {"X-SMC": "1"})
        assert code == 200 and body["followed"] == ["GBPUSD", "USDJPY"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_published_file_names_are_safe_and_the_page_computes_the_same():
    names = ["EURUSD", "EURUSD.r", "#US30", "US30-cash_m", "GER40!", "XAU/USD", "..", "ÖL"]
    keys = [file_key(n) for n in names]
    assert keys[0] == "EURUSD" and keys[1] == "EURUSD~2e~r" and keys[3] == "US30-cash_m" and keys[6] == "~2e~~2e~"
    assert len(set(keys)) == len(names) and all(set(k) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-~") for k in keys)
    if shutil.which("node") is None:
        print("      node non installato: confronto con la pagina saltato")
        return
    script = ("const p = require(process.argv[1]); const n = JSON.parse(process.argv[2]);"
              "console.log(JSON.stringify(n.map((x) => [p.fileKey(x), p.fileOf('/api/chart?symbol=' + encodeURIComponent(x) + '&tf=15m')])))")
    r = subprocess.run(["node", "-e", script, str(ROOT / "web" / "published.js"), json.dumps(names)],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert [o[0] for o in out] == keys and out[1][1] == "chart/EURUSD~2e~r_15m.json"
