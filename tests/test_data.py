"""Test di connettori, normalizzatori e filtro news."""
from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from connectors.calendar import CalendarCSV
from connectors.ohlc import DukascopyCSV, MT5ExportCSV
from engine.news_filter import ABSENT, BLOCKED, OK, news_codes, news_state
from engine.tfdata import to_ns
from normalizers.calendar import CalendarFeed, normalize_events
from normalizers.ohlc import normalize
from normalizers.resample import resample
from normalizers.sessions import ny_wall_ns, session_name, wall_hour
from tests.helpers import make_frame

NEWS = {"impact": ["HIGH"], "block_before_min": 30, "block_after_min": 30, "max_age_min": 240, "lookahead_hours": 2}
SESSIONS = {"ASIA": [18, 3], "LONDON": [3, 8], "NEW_YORK": [8, 17], "overlap": [8, 12]}
MIN = 60_000_000_000


def _week(start):
    idx = pd.date_range(start, periods=5 * 288, freq="5min", tz="UTC").as_unit("ns")
    df = pd.DataFrame({"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0, "volume": 1.0, "spread": np.nan}, index=idx)
    df.index.name = "ts"
    return df


def test_resample_anchor_17_new_york():
    for start, utc_hour in (("2024-01-07 22:00", 22), ("2024-07-07 21:00", 21)):   # inverno, estate
        df = _week(start)
        d1 = resample(df, "1D", "5m")
        assert len(d1) == 5 and set(d1.index.hour) == {utc_hour}
        h4 = resample(df, "4H", "5m")
        assert len(h4) == 30
        assert set(wall_hour(ny_wall_ns(h4.index.asi8)).astype(int)) == {17, 21, 1, 5, 9, 13}
        assert float(d1["volume"].iloc[0]) == 288.0


def test_session_names():
    assert session_name(to_ns("2024-01-10 14:00"), SESSIONS) == ("NEW_YORK", True)     # 09:00 NY
    assert session_name(to_ns("2024-01-10 09:00"), SESSIONS) == ("LONDON", False)      # 04:00 NY
    assert session_name(to_ns("2024-01-10 02:00"), SESSIONS) == ("ASIA", False)        # 21:00 NY


def test_normalize_drops_flat_and_duplicates():
    raw = make_frame([(1, 2, 0.5, 1.5), (1.5, 1.5, 1.5, 1.5), (1.5, 2, 1, 1.8), (1.8, 2.1, 1.7, 2.0)], tf="5m")
    raw.iloc[1, raw.columns.get_loc("volume")] = 0.0          # candela piatta a volume zero
    raw = raw.reset_index().rename(columns={"ts": "time"})
    raw = pd.concat([raw, raw.iloc[[3]]], ignore_index=True)   # duplicato
    df, rep = normalize(raw, "5m")
    assert len(df) == 3 and rep["dropped_flat"] == 1 and rep["dropped_duplicates"] == 1
    assert str(df.index.tz) == "UTC" and df.index.unit == "ns"


def test_normalize_resamples_finer_input():
    idx = pd.date_range("2024-01-02 00:00", periods=10, freq="1min", tz="UTC")
    raw = pd.DataFrame({"time": idx, "open": np.arange(10.0), "high": np.arange(10.0) + 1,
                        "low": np.arange(10.0) - 1, "close": np.arange(10.0) + 0.5, "volume": 1.0})
    df, _ = normalize(raw, "5m")
    assert len(df) == 2
    assert df.iloc[0].to_dict() | {"spread": 0} == {"open": 0.0, "high": 5.0, "low": -1.0, "close": 4.5,
                                                       "volume": 5.0, "spread": 0}


def test_csv_connectors_timezones():
    with tempfile.TemporaryDirectory() as tmp:
        duka = Path(tmp) / "duka.csv"
        duka.write_text("Gmt time,Open,High,Low,Close,Volume\n"
                        "02.01.2024 00:00:00.000,1.1,1.2,1.0,1.15,100\n"
                        "02.01.2024 00:05:00.000,1.15,1.25,1.1,1.2,120\n", encoding="utf-8")
        raw = DukascopyCSV(str(duka), {"source_tz": "UTC"}).fetch()
        assert raw["time"].iloc[0] == pd.Timestamp("2024-01-02 00:00", tz="UTC") and raw["close"].iloc[1] == 1.2

        local = Path(tmp) / "duka_local.csv"
        local.write_text("Local time,Open,High,Low,Close,Volume\n"
                         "02.01.2024 01:00:00.000 GMT+0100,1.1,1.2,1.0,1.15,100\n", encoding="utf-8")
        assert DukascopyCSV(str(local)).fetch()["time"].iloc[0] == pd.Timestamp("2024-01-02 00:00", tz="UTC")

        mt5 = Path(tmp) / "mt5.csv"
        mt5.write_text("<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>\n"
                       "2024.01.02\t00:00:00\t1.1\t1.2\t1.0\t1.15\t100\t0\t8\n"
                       "2024.07.02\t00:00:00\t1.1\t1.2\t1.0\t1.15\t100\t0\t8\n", encoding="utf-8")
        raw = MT5ExportCSV(str(mt5), {"source_tz": "NY+7"}, {"point": 0.00001}).fetch()
        # mezzanotte del server = 17:00 di New York = 22:00 UTC d'inverno, 21:00 UTC d'estate
        assert list(raw["time"]) == [pd.Timestamp("2024-01-01 22:00", tz="UTC"), pd.Timestamp("2024-07-01 21:00", tz="UTC")]
        assert abs(raw["spread"].iloc[0] - 0.00008) < 1e-12

        cal = Path(tmp) / "cal.csv"
        cal.write_text("datetime_utc,currency,impact,title\n2024-01-05 13:30,usd,High,NFP\n", encoding="utf-8")
        feed = CalendarCSV(str(cal)).fetch()
        assert feed.currencies == {"USD"} and feed.events["impact"].iloc[0] == "HIGH" and feed.fetched_at is None


def _feed(events, fetched_at, currencies=("USD", "EUR")):
    raw = pd.DataFrame(events, columns=["time", "currency", "impact", "title"])
    raw["time"] = pd.to_datetime(raw["time"], utc=True)
    return CalendarFeed("test", normalize_events(raw), fetched_at, to_ns("2024-01-01"), to_ns("2024-01-08"), set(currencies))


def test_news_never_implicit_ok():
    t = to_ns("2024-01-05 13:00")
    cur = ["EUR", "USD"]
    events = [("2024-01-05 13:20", "USD", "HIGH", "NFP"), ("2024-01-05 15:00", "USD", "MEDIUM", "ISM")]
    state = lambda feed, at=t, **kw: (lambda s: (s["status"], s["reason"]))(news_state(feed, at, cur, NEWS, **kw))

    assert state(None) == ("DATI_ASSENTI", "FEED_ASSENTE")
    assert state(_feed(events, None)) == ("DATI_ASSENTI", "FRESCHEZZA_SCONOSCIUTA")
    assert state(_feed(events, t - 241 * MIN)) == ("DATI_ASSENTI", "FEED_SCADUTO")
    assert state(_feed(events, t, ("USD",))) == ("DATI_ASSENTI", "VALUTA_NON_COPERTA")
    assert state(_feed(events, to_ns("2024-01-07 23:00"), ), at=to_ns("2024-01-07 23:00")) == ("DATI_ASSENTI", "FINESTRA_NON_COPERTA")
    assert news_state(_feed(events, t), t, [], NEWS)["reason"] == "VALUTE_STRUMENTO_NON_CONFIGURATE"

    fresh = _feed(events, t)
    assert state(fresh)[0] == "BLOCCATO_NEWS"                                   # evento tra 20 minuti
    assert state(fresh, at=to_ns("2024-01-05 13:45"), now=t)[0] == "BLOCCATO_NEWS"   # evento 25 minuti fa
    assert state(fresh, at=to_ns("2024-01-05 12:49"), now=t)[0] == "VERIFICATO_OK"   # mancano 31 minuti
    assert state(fresh, at=to_ns("2024-01-05 14:45"), now=t)[0] == "VERIFICATO_OK"   # l'evento MEDIUM non blocca

    times = np.array([to_ns(x) for x in ("2024-01-05 12:49", "2024-01-05 13:00", "2024-01-09 10:00")], dtype="int64")
    assert list(news_codes(fresh, times, cur, NEWS)) == [OK, BLOCKED, ABSENT]
    assert list(news_codes(None, times, cur, NEWS)) == [ABSENT] * 3
