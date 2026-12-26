"""Test di M2: fonti live, servizio e API locali (nessun terminale e nessuna rete richiesti)."""
from __future__ import annotations

import json
import threading
import types
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np
import pandas as pd

from connectors.live.mt5_terminal import MT5Source
from engine.config import load_config, load_instruments
from engine.context import build_context
from engine.pipeline import snapshot
from engine.tfdata import NS, to_ns
from server.app import already_running, make_handler
from server.service import LiveService
from tests.helpers import synth_5m

STEP = 300 * NS


class FakeSource:
    """Fonte finta con orologio comandato dal test. Include la candela in formazione, come MT5."""

    def __init__(self, df: pd.DataFrame, now: int):
        self.df, self.now = df, int(now)
        self.fail = False

    def now_ns(self) -> int:
        return self.now

    def fetch(self, symbol: str, bars: int) -> pd.DataFrame:
        if self.fail:
            raise RuntimeError("fonte caduta")
        ts = self.df.index.as_unit("ns").asi8
        return self.df[ts <= self.now].tail(bars).reset_index().rename(columns={"ts": "time"})

    def meta(self, symbol: str) -> dict:
        return {"feed_id": "fake", "connector": "fake", "mode": "LIVE", "instrument_type": "CFD",
                "price_type": "BID", "source_tz": "UTC"}

    def close(self) -> None:
        pass


def _service(minutes_into_candle: int = 2):
    df = synth_5m(days=30)
    ts = df.index.as_unit("ns").asi8
    k = len(df) - 200
    src = FakeSource(df, ts[k] + minutes_into_candle * 60 * NS)     # la candela k è aperta da pochi minuti
    return LiveService(src, ["EURUSD"]), src, ts, k


def test_service_drops_forming_candle_and_updates_on_close():
    svc, src, ts, k = _service()
    assert svc.refresh("EURUSD") is True
    snap = svc.snapshot("EURUSD")
    assert to_ns(snap["as_of"]["close_time"]) == ts[k], "l'analisi deve fermarsi all'ultima candela chiusa"
    assert svc.refresh("EURUSD") is False, "nessuna candela nuova: niente ricalcolo"
    assert svc.states["EURUSD"].version == 1
    src.now = ts[k] + STEP + NS                                     # la candela k si chiude
    assert svc.refresh("EURUSD") is True
    assert to_ns(svc.snapshot("EURUSD")["as_of"]["close_time"]) == ts[k] + STEP
    assert svc.states["EURUSD"].version == 2


def test_live_snapshot_never_valid_without_news_and_flags_stale_feed():
    svc, src, ts, k = _service()
    svc.refresh("EURUSD")
    snap = svc.snapshot("EURUSD")
    assert snap["news_status"] == "DATI_ASSENTI" and snap["verdict"]["state"] != "VALIDO"
    assert snap["live"]["feed_stale"] is False
    # feed fermo: l'orologio avanza di un'ora a mercato aperto ma non arrivano candele
    ctx = svc.states["EURUSD"].ctx
    open_now = to_ns("2024-02-07T10:00:00Z")                        # mercoledì mattina
    T = int(ctx.base.ct[ctx.base.idx_asof(open_now - 3600 * NS)])
    stale = snapshot(ctx, T, None, now=open_now, live=True)
    assert stale["live"]["feed_stale"] is True and "FEED_FERMO" in stale["verdict"]["reasons"]
    assert stale["verdict"]["state"] == "NO_TRADE"
    closed_now = to_ns("2024-02-10T12:00:00Z")                      # sabato: candele ferme ma è normale
    weekend = snapshot(ctx, T, None, now=closed_now, live=True)
    assert weekend["live"]["feed_stale"] is False
    # ...ma la candela era stata presa a mercato aperto: in live conta l'orologio reale
    assert snapshot(ctx, T, None)["market_state"]["market_open"] is True
    assert weekend["market_state"]["market_open"] is False
    assert "MERCATO_CHIUSO" in weekend["verdict"]["reasons"] and weekend["verdict"]["state"] == "NO_TRADE"
    assert all("MERCATO_CHIUSO" in s["blocking_reasons"] for s in weekend["setups"])
    assert "chiuso in questo momento" in weekend["briefing"][-1]["text"]


def test_service_survives_source_failure():
    svc, src, ts, k = _service()
    svc.refresh("EURUSD")
    src.fail = True
    assert svc.refresh("EURUSD") is False
    st = svc.status()["symbols"]["EURUSD"]
    assert st["error"] and st["ready"], "l'errore si mostra, l'ultima analisi buona resta disponibile"
    # ...ma non può dare un via libera: verdetto bloccato finché la fonte non torna
    down = svc.snapshot("EURUSD")
    assert down["verdict"]["state"] == "NO_TRADE" and "FONTE_IN_ERRORE" in down["verdict"]["reasons"]
    assert down["live"]["source_error"] and "non risponde" in down["briefing"][-1]["text"]
    assert all("FONTE_IN_ERRORE" in s["blocking_reasons"] and s["state"] != "VALIDO" for s in down["setups"])
    src.fail = False
    svc.refresh("EURUSD")
    assert svc.status()["symbols"]["EURUSD"]["error"] is None
    back = svc.snapshot("EURUSD")
    assert back["live"]["source_error"] is None and "FONTE_IN_ERRORE" not in back["verdict"]["reasons"]


def test_chart_payload_matches_engine_arrays():
    svc, src, ts, k = _service()
    svc.refresh("EURUSD")
    ctx = svc.states["EURUSD"].ctx
    for tf in ("5m", "1H", "4H"):
        c = svc.chart("EURUSD", tf, 300)
        d = ctx.tfs[tf]
        assert [x["time"] for x in c["candles"]] == (d.ts[-len(c["candles"]):] // NS).tolist()
        assert abs(c["candles"][-1]["close"] - d.c[-1]) < 1e-5
        T = svc.states["EURUSD"].last_close
        assert all(e["time"] * NS < T for e in c["events"]), "nessun evento oltre l'ultima chiusura"
        assert bool(c["candles"][-1].get("forming")) == bool(d.ct[-1] > T)
    assert c["as_of"] == svc.snapshot("EURUSD")["as_of"]["close_time"]


def _fake_mt5(server_times, tick_time, spread_points=12):
    rates = np.zeros(len(server_times), dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"),
                                               ("close", "f8"), ("tick_volume", "i8"), ("spread", "i4")])
    rates["time"] = server_times
    rates["open"], rates["high"], rates["low"], rates["close"] = 1.10, 1.11, 1.09, 1.105
    rates["tick_volume"], rates["spread"] = 50, spread_points
    m = types.SimpleNamespace(
        TIMEFRAME_M5=5, shutdown=lambda: None, last_error=lambda: (1, "ok"),
        symbol_select=lambda name, on: name == "EURUSD.x",
        copy_rates_from_pos=lambda name, tf, pos, n: rates[-n:],
        symbol_info_tick=lambda name: types.SimpleNamespace(time=tick_time))
    m.up, m.linked, m.inits = True, False, 0                        # terminale aperto; collegamento attivo; tentativi

    def initialize():
        m.inits += 1
        m.linked = m.up
        return m.up
    m.initialize = initialize
    m.terminal_info = lambda: types.SimpleNamespace(connected=True) if m.up and m.linked else None
    return m


def test_mt5_source_converts_server_time_and_spread():
    inst = {"EURUSD": {"point": 0.00001, "mt5_symbol": "EURUSD.x"}}
    utc_now = to_ns("2024-01-10T12:00:00Z")                         # inverno: New York = UTC-5, server = UTC+2
    server = lambda utc_ns: int(utc_ns // NS) + 2 * 3600
    times = [server(utc_now - (3 - i) * STEP) for i in range(4)]
    src = MT5Source({"source_tz": "NY+7"}, inst, module=_fake_mt5(times, server(utc_now - 5 * NS)))
    src.now_ns = lambda: utc_now
    raw = src.fetch("EURUSD", 4)
    assert [int(t.value) for t in raw["time"]] == [utc_now - (3 - i) * STEP for i in range(4)]
    assert abs(raw["spread"].iloc[0] - 0.00012) < 1e-12
    assert src.meta("EURUSD")["tz_check"] == "OK" and src.meta("EURUSD")["terminal_connected"] is True
    # terminale chiuso: errore chiaro; riaperto: il connettore si ricollega da solo
    fake = src.mt5
    fake.up, fake.linked, fake.inits = False, False, 0             # il terminale viene chiuso: il collegamento cade
    try:
        src.fetch("EURUSD", 4)
        raise AssertionError("a terminale chiuso doveva fermarsi")
    except RuntimeError as e:
        assert "non raggiungibile" in str(e)
    fake.up = True
    assert len(src.fetch("EURUSD", 4)) == 4 and fake.inits == 2, "un tentativo fallito, poi ricollegato"
    # estate: New York = UTC-4, server = UTC+3
    summer = to_ns("2024-07-10T12:00:00Z")
    src2 = MT5Source({"source_tz": "NY+7"}, inst, module=_fake_mt5([int(summer // NS) + 3 * 3600], int(summer // NS) + 3 * 3600))
    src2.now_ns = lambda: summer
    assert int(src2.fetch("EURUSD", 1)["time"].iloc[0].value) == summer


def test_mt5_source_stops_on_wrong_timezone_and_unknown_symbol():
    utc_now = to_ns("2024-01-10T12:00:00Z")
    tick_server = int(utc_now // NS) + 3 * 3600                     # il broker è a UTC+3 ma dichiaro NY+7 (= UTC+2)
    inst = {"EURUSD": {"point": 0.00001, "mt5_symbol": "EURUSD.x"}, "GBPUSD": {"point": 0.00001}}
    src = MT5Source({"source_tz": "NY+7"}, inst, module=_fake_mt5([tick_server - 300], tick_server))
    src.now_ns = lambda: utc_now
    for symbol, expected in (("EURUSD", "futuro"), ("GBPUSD", "non esiste")):
        try:
            src.fetch(symbol, 1)
            raise AssertionError(f"{symbol}: doveva fermarsi")
        except RuntimeError as e:
            assert expected in str(e), str(e)


def test_http_api_local_only():
    svc, src, ts, k = _service()
    svc.refresh("EURUSD")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_port
    httpd.RequestHandlerClass = make_handler(svc, {"D": {"label": "SPERIMENTALE"}}, port)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        def get(path, host=None):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Host": host} if host else {})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()

        code, body = get("/api/status")
        assert code == 200 and json.loads(body)["symbols"]["EURUSD"]["ready"] is True
        code, body = get("/api/snapshot?symbol=EURUSD")
        assert code == 200 and json.loads(body)["schema_version"] == "1.5"
        code, body = get("/api/chart?symbol=EURUSD&tf=15m&limit=50")
        assert code == 200 and len(json.loads(body)["candles"]) == 50
        assert get("/")[0] == 200 and get("/static/app.js")[0] == 200
        assert get("/api/snapshot?symbol=XXX")[0] == 404
        assert get("/api/chart?symbol=EURUSD&tf=7m")[0] == 404
        assert get("/static/../config/default.yaml")[0] == 404
        assert get("/static/..%2Fconfig%2Fdefault.yaml")[0] == 404
        assert get("/api/status", host="evil.example")[0] == 403
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_daily_history_makes_1d_structure_independent_of_window():
    """Il trend 1D non deve dipendere da quante candele base sono caricate: con la storia giornaliera
    nativa, una finestra corta dà la stessa struttura 1D di tutta la storia."""
    from normalizers.resample import resample
    cfg = load_config()
    df = synth_5m(days=420, seed=3)
    full = build_context(df, "EURUSD", cfg)
    win = df.iloc[-6000:]                                           # circa un mese di candele base
    plain = build_context(win, "EURUSD", cfg)
    first = resample(win, "1D", "5m").index[0]
    daily = resample(df, "1D", "5m")
    ext = build_context(win, "EURUSD", cfg, daily_history=daily[daily.index <= first])
    n = len(ext.tfs["1D"]) - 1
    t0 = int(ext.tfs["1D"].ts[1])
    key = lambda st: [(e.id, e.type, e.direction, round(e.price, 6)) for e in st.events if e.ts >= t0]
    assert np.array_equal(full.structure["1D"].trend[-n:], ext.structure["1D"].trend[1:])
    assert key(full.structure["1D"]) == key(ext.structure["1D"])
    assert [(s.id, s.price) for s in full.swings["1D"] if s.ts >= t0] == [(s.id, s.price) for s in ext.swings["1D"] if s.ts >= t0]
    assert ext.daily_history_days > 250 and plain.daily_history_days == len(plain.tfs["1D"]) < 40
    days = snapshot(ext, None, None)["htf"]["1D"]["history_days"]           # solo giornate già chiuse all'istante analizzato
    assert days in (ext.daily_history_days, ext.daily_history_days - 1)
    assert all(0 <= e.origin_idx <= e.idx and 0 <= e.broken_idx <= e.idx for e in ext.structure["1D"].events)
    # il resto dell'analisi non cambia: stessi livelli, stessa struttura sugli altri timeframe
    assert [l.id for l in plain.levels] == [l.id for l in ext.levels]
    assert all(np.array_equal(plain.structure[tf].trend, ext.structure[tf].trend) for tf in ("4H", "1H", "15m"))
    # storia non allineata alle 17:00 di New York, o staccata dalle candele base: non si usa
    old = daily[daily.index <= first]
    shifted = old.set_axis(old.index + pd.Timedelta(hours=2))
    assert build_context(win, "EURUSD", cfg, daily_history=shifted).daily_history_days == len(plain.tfs["1D"])
    assert build_context(win, "EURUSD", cfg, daily_history=old.iloc[:-30]).daily_history_days == len(plain.tfs["1D"])


def test_service_asks_the_source_for_daily_history():
    svc, src, ts, k = _service()
    from normalizers.resample import resample
    asked = []

    def daily_history(symbol, bars):
        asked.append((symbol, bars))
        d = resample(synth_5m(days=30), "1D", "5m")
        return d.reset_index().rename(columns={"ts": "time"})
    src.daily_history = daily_history
    svc.refresh("EURUSD")
    assert asked == [("EURUSD", svc.cfg["live"]["daily_history_bars"])]
    src.daily_history = lambda symbol, bars: (_ for _ in ()).throw(RuntimeError("storia non disponibile"))
    src.now = ts[k] + STEP + NS
    assert svc.refresh("EURUSD") is True, "senza storia giornaliera l'analisi va avanti lo stesso"
    assert svc.status()["symbols"]["EURUSD"]["error"] is None


def test_quiet_hours_are_not_missing_data_nor_a_broken_feed():
    """Pausa propria degli indici (16:00-17:00 New York): candele assenti = normale, non dati incompleti."""
    from normalizers.quality import missing_cumulative
    a, b = to_ns("2024-02-07T21:10:00Z"), to_ns("2024-02-07T23:00:00Z")   # 16:10 -> 18:00 di New York (inverno)
    ts_gap = np.array([a - STEP, a, b, b + STEP], dtype="int64")           # mancano 16:15-17:00; 17-18 è rollover
    assert int(missing_cumulative(ts_gap, STEP)[-1]) == 9
    assert int(missing_cumulative(ts_gap, STEP, [16.0, 17.0])[-1]) == 0
    svc, src, ts, k = _service()
    svc.refresh("EURUSD")
    ctx = svc.states["EURUSD"].ctx
    now = to_ns("2024-02-07T21:40:00Z")                                    # mercoledì 16:40 di New York
    T = int(ctx.base.ct[ctx.base.idx_asof(now - 1800 * NS)])
    stale = snapshot(ctx, T, None, now=now, live=True)
    assert stale["live"]["feed_stale"] is True and "FEED_FERMO" in stale["verdict"]["reasons"]
    ctx.instrument = {**ctx.instrument, "quiet_hours_ny": [16.0, 17.0]}
    quiet = snapshot(ctx, T, None, now=now, live=True)
    assert quiet["live"]["feed_stale"] is False and quiet["market_state"]["market_open"] is False
    assert "MERCATO_CHIUSO" in quiet["verdict"]["reasons"] and quiet["verdict"]["state"] == "NO_TRADE"


def test_second_start_is_recognised_instead_of_failing_on_the_port():
    """Doppio clic due volte: la seconda riconosce l'app già avviata; una porta di un altro programma dà un errore chiaro."""
    import socket
    from http.server import BaseHTTPRequestHandler
    with socket.socket() as s:                                      # una porta sicuramente libera
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    assert already_running("127.0.0.1", free) is None

    svc, src, ts, k = _service()
    svc.refresh("EURUSD")
    ours = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc, {}, 0))
    port = ours.server_address[1]
    ours.RequestHandlerClass = make_handler(svc, {}, port)
    threading.Thread(target=ours.serve_forever, daemon=True).start()

    class Other(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            body = b"<html>altro programma</html>"
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)
    other = ThreadingHTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        assert already_running("127.0.0.1", port) is True
        assert already_running("127.0.0.1", other.server_address[1]) is False
    finally:
        ours.shutdown(); ours.server_close(); other.shutdown(); other.server_close()


def test_keep_awake_request_is_accepted_and_released():
    import sys
    from server.power import keep_awake
    if sys.platform == "win32":
        assert keep_awake(True) is True and keep_awake(False) is True
    else:
        assert keep_awake(True) is False
