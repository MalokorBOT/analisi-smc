"""Scarica candele bid a 1 minuto dal datafeed pubblico Dukascopy e produce un CSV a 5 minuti.

  python tools/download_dukascopy.py --symbols EURUSD GBPUSD NAS100 US30 --start 2024-01-01 --end 2026-12-24

- Un file al giorno per strumento; i file grezzi restano in data/raw/dukascopy/ e non vengono
  riscaricati (i giorni senza dati sono segnati con un file vuoto).
- Gli orari del feed sono UTC. I prezzi sono interi: vanno divisi per la scala dello strumento.
- L'output data/<SIMBOLO>_5m.csv si legge con --feed dukascopy_csv.
"""
from __future__ import annotations

import argparse
import http.client
import lzma
import struct
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from normalizers.ohlc import normalize  # noqa: E402

HOST = "datafeed.dukascopy.com"
URL = "/datafeed/{sym}/{y}/{m:02d}/{d:02d}/{side}_candles_min_1.bi5"
HEADERS = {"User-Agent": "Mozilla/5.0", "Connection": "keep-alive", "Accept": "*/*"}
_local = threading.local()
# simbolo nostro -> (simbolo Dukascopy, scala dei prezzi)
SYMBOLS = {
    "EURUSD": ("EURUSD", 1e5), "GBPUSD": ("GBPUSD", 1e5),
    "NAS100": ("USATECHIDXUSD", 1e3), "US30": ("USA30IDXUSD", 1e3),
}
RECORD = struct.Struct(">5If")      # secondi dall'inizio del giorno, open, close, low, high, volume
RAW = ROOT / "data" / "raw" / "dukascopy"


def _connection(renew: bool = False) -> http.client.HTTPSConnection:
    """Una connessione persistente per thread: aprirla è lento, riusarla è veloce."""
    conn = getattr(_local, "conn", None)
    if conn is None or renew:
        if conn is not None:
            conn.close()
        conn = http.client.HTTPSConnection(HOST, timeout=25)
        _local.conn = conn
    return conn


def fetch_day(sym: str, day: date, side: str = "BID", retries: int = 6) -> tuple[bytes, str]:
    """Restituisce (contenuto, esito). esito: cache | ok | vuoto | errore."""
    path = RAW / sym / side / f"{day.isoformat()}.bi5"
    if path.exists():
        return path.read_bytes(), "cache"
    url = URL.format(sym=sym, y=day.year, m=day.month - 1, d=day.day, side=side)   # mesi da 0 nel feed
    for attempt in range(retries):
        try:
            conn = _connection()
            conn.request("GET", url, headers=HEADERS)
            resp = conn.getresponse()
            data = resp.read()
            if resp.status == 200:
                break
            if resp.status == 404:
                data = b""
                break
            raise OSError(f"HTTP {resp.status}")
        except Exception:
            _connection(renew=True)
            time.sleep(1 + attempt)
    else:
        return b"", "errore"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data, "ok" if data else "vuoto"


def decode(data: bytes, day: date, scale: float) -> pd.DataFrame | None:
    if not data:
        return None
    raw = lzma.decompress(data)
    n = len(raw) // RECORD.size
    if n == 0:
        return None
    arr = np.frombuffer(raw[:n * RECORD.size], dtype=np.dtype(
        [("t", ">u4"), ("o", ">u4"), ("c", ">u4"), ("l", ">u4"), ("h", ">u4"), ("v", ">f4")]))
    start = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
    return pd.DataFrame({
        "time": pd.to_datetime(start + arr["t"].astype("int64"), unit="s", utc=True),
        "open": arr["o"] / scale, "high": arr["h"] / scale, "low": arr["l"] / scale, "close": arr["c"] / scale,
        "volume": arr["v"].astype("float64"),
    })


def download(symbol: str, start: date, end: date, workers: int = 6) -> tuple[pd.DataFrame, dict]:
    duka, scale = SYMBOLS[symbol]
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    days = [d for d in days if d.weekday() != 5]      # il sabato UTC il mercato è sempre chiuso
    stats = {"cache": 0, "ok": 0, "vuoto": 0, "errore": 0}
    frames, failed = [], []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, (day, (data, outcome)) in enumerate(zip(days, pool.map(lambda d: fetch_day(duka, d), days)), 1):
            stats[outcome] += 1
            if outcome == "errore":
                failed.append(day.isoformat())
            df = decode(data, day, scale)
            if df is not None:
                frames.append(df)
            if n % 100 == 0 or n == len(days):
                print(f"  {symbol}: {n}/{len(days)} giorni  {stats}", flush=True)
    stats["falliti"] = failed
    return (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()), stats


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Storico Dukascopy -> CSV a 5 minuti")
    ap.add_argument("--symbols", nargs="+", default=list(SYMBOLS))
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out-dir", default="data", help="cartella dei CSV, relativa al progetto (la cache grezza resta condivisa)")
    args = ap.parse_args(argv)
    out_dir = ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    rc = 0
    for symbol in args.symbols:
        raw, stats = download(symbol, start, end, args.workers)
        if raw.empty:
            print(f"{symbol}: nessun dato scaricato {stats}")
            rc = 1
            continue
        df, rep = normalize(raw, "5m")
        out = out_dir / f"{symbol}_5m.csv"
        csv = df.drop(columns=["spread"]).reset_index()
        csv.insert(0, "timestamp", csv.pop("ts").astype("int64") // 1_000_000)
        csv.to_csv(out, index=False)
        print(f"{symbol}: {len(df)} candele 5m, {df.index[0]} -> {df.index[-1]}, "
              f"{out.stat().st_size / 1e6:.1f} MB  |  {rep}")
        if stats["falliti"]:
            rc = 1
            print(f"{symbol}: GIORNI NON SCARICATI ({len(stats['falliti'])}): {stats['falliti'][:20]}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
