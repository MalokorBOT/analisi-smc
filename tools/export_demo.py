"""Esporta una demo statica del replay: file JSON precalcolati + pagina, pubblicabile su GitHub Pages.

  python tools/export_demo.py --out demo_site --start 2026-12-14T00:00:00Z --end 2026-12-18T22:00:00Z

Per ogni passo del replay salva lo snapshot che il motore produce in quell'istante (solo candele
già chiuse) e l'ultima candela di ogni timeframe. La pagina non calcola nulla: mostra, per l'istante
scelto, ciò che il motore sapeva allora. Il codice del motore non viene copiato nella demo.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from connectors.ohlc.csv_dukascopy import DukascopyCSV  # noqa: E402
from engine.config import load_config, load_feeds, load_instruments  # noqa: E402
from engine.context import build_context  # noqa: E402
from engine.pipeline import _digits, snapshot  # noqa: E402
from engine.strategies import generate_all  # noqa: E402
from engine.tfdata import NS, iso, tf_ns, to_ns  # noqa: E402
from normalizers.ohlc import normalize  # noqa: E402
from normalizers.resample import bin_starts  # noqa: E402
from server.app import _clean  # noqa: E402
from server.history import strategy_stats  # noqa: E402

HISTORY = {"5m": 600, "15m": 800, "30m": 800, "1H": 900, "4H": 500, "1D": 200}   # candele prima della finestra

README = """# Analisi SMC — demo statica

Riproduzione di una settimana di mercato ({start} → {end}, orari UTC) su EUR/USD, GBP/USD, NAS100 e US30.
Livelli, zone e verdetti sono precalcolati da un motore deterministico: la pagina si limita a mostrarli.

- Dati: prezzi bid storici Dukascopy, candele a 5 minuti.
- Le strategie A, B e D sono **sperimentali**: sui dati storici misurati non mostrano un vantaggio.
- Il filtro news non è collegato: per questo il verdetto non è mai "VALIDO".

Dimostrazione tecnica. Non è un servizio di segnali e non è una consulenza finanziaria.
"""


def dump(path: Path, obj) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(_clean(obj), ensure_ascii=False, separators=(",", ":"))
    path.write_text(text, encoding="utf-8")
    return len(text.encode("utf-8"))


def export_symbol(symbol: str, out: Path, cfg: dict, instrument: dict, feed_cfg: dict,
                  t0: int, t1: int, step: int, data_dir: Path) -> int:
    raw = DukascopyCSV(str(data_dir / f"{symbol}_5m.csv"), feed_cfg, instrument).fetch(
        symbol, end_utc=pd.Timestamp(t1, unit="ns", tz="UTC"))            # niente oltre la fine della finestra
    df, report = normalize(raw, cfg["base_tf"])
    df = df.tail(int(cfg["live"]["lookback_bars"]))
    meta = {"feed_id": f"demo:{symbol}", "connector": "replay", "mode": "DEMO", "provider": "Dukascopy",
            "instrument_type": feed_cfg.get("instrument_type", "CFD"), "price_type": feed_cfg.get("price_type", "BID"),
            "source_tz": "UTC", "provider_symbol": symbol, "base_tf": cfg["base_tf"],
            "day_boundary": "17:00 America/New_York"}
    ctx = build_context(df, symbol, cfg, instrument, meta, report)
    setups = generate_all(ctx)
    nd = _digits(instrument)
    sec = lambda t: int(int(t) // NS)
    size = 0

    chart = {}
    for tf in cfg["timeframes"]:
        d = ctx.tfs[tf]
        a = max(0, d.idx_from(t0) - HISTORY[tf])
        if a == 0 and tf != cfg["base_tf"]:
            a = 1                       # la prima candela di un TF alto è tagliata dall'inizio dello storico: non si mostra
        r = lambda arr: np.round(arr[a:], nd).tolist()
        chart[tf] = {
            "candles": [list(x) for x in zip((d.ts[a:] // NS).tolist(), r(d.o), r(d.h), r(d.l), r(d.c))],
            "swings": [[sec(s.ts), round(s.price, nd), s.kind, sec(s.confirmed_at)]
                       for s in ctx.swings[tf] if s.ts >= d.ts[a] and s.confirmed_at <= t1],
            "events": [{"id": e.id, "type": e.type, "direction": e.direction, "time": sec(e.ts), "price": round(e.price, nd),
                        "from_time": sec(d.ts[e.broken_idx]), "displacement": bool(e.displacement), "known": sec(e.confirmed_at)}
                       for e in ctx.structure[tf].events if e.ts >= d.ts[a] and e.confirmed_at <= t1],
            "dojis": [[sec(x.ts), x.kind, bool(x.cluster), sec(x.confirmed_at)]
                      for x in ctx.dojis.get(tf, ()) if x.ts >= d.ts[a] and x.confirmed_at <= t1],
        }
    size += dump(out / "data" / symbol / "chart.json", chart)

    base = ctx.base
    bins = {tf: bin_starts(base.ts, tf) for tf in cfg["timeframes"]}
    days: dict[str, dict] = {}
    for t in range(t0, t1 + 1, step):
        j = base.idx_asof(t)
        T = int(base.ct[j])
        snap = snapshot(ctx, t, None, now=t, setups=setups, live=True)
        snap["generated_at"] = iso(t)
        last = {}
        for tf, b in bins.items():                                      # ultima candela del TF, fatta solo di 5m chiuse
            a = int(np.searchsorted(b, b[j], "left"))
            ohlc = np.round([base.o[a], base.h[a:j + 1].max(), base.l[a:j + 1].min(), base.c[j]], nd).tolist()
            last[tf] = [sec(b[j]), *ohlc, bool(int(b[j]) + tf_ns(tf) > T)]      # stesso arrotondamento del servizio
        days.setdefault(iso(t)[:10], {})[str(sec(t))] = {"snap": snap, "last": last}
    for day, steps in days.items():
        size += dump(out / "data" / symbol / f"{day}.json", steps)
    return size


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Demo statica del replay")
    ap.add_argument("--out", default="demo_site")
    ap.add_argument("--symbols", nargs="+", default=None)
    ap.add_argument("--start", required=True, help="inizio UTC (ISO)")
    ap.add_argument("--end", required=True, help="fine UTC (ISO)")
    ap.add_argument("--step-min", type=int, default=15)
    ap.add_argument("--data-dir", default="data")
    args = ap.parse_args(argv)

    cfg, instruments, feed_cfg = load_config(), load_instruments(), load_feeds()["replay"]
    symbols = args.symbols or list(instruments)
    out = Path(args.out) if Path(args.out).is_absolute() else ROOT / args.out
    t0, t1, step = to_ns(args.start), to_ns(args.end), args.step_min * 60 * NS
    if (out / "data").exists():
        shutil.rmtree(out / "data")

    total = 0
    for s in symbols:
        n = export_symbol(s, out, cfg, instruments[s], feed_cfg, t0, t1, step, ROOT / args.data_dir)
        total += n
        print(f"{s}: {n / 1e6:.1f} MB", flush=True)

    steps = list(range(t0, t1 + 1, step))
    total += dump(out / "data" / "manifest.json", {
        "window": {"start": iso(t0), "end": iso(t1)}, "start_s": t0 // NS, "step_seconds": step // NS, "steps": len(steps),
        "symbols": symbols, "timeframes": cfg["timeframes"], "base_tf": cfg["base_tf"],
        "instruments": {s: {"digits": _digits(instruments[s]), "point": instruments[s].get("point")} for s in symbols},
        "strategy_stats": strategy_stats(ROOT / "reports", list(instruments)),
        "source": "Dukascopy, prezzi bid storici, candele a 5 minuti",
    })
    web = ROOT / "web"
    shutil.copyfile(web / "demo.html", out / "index.html")
    for name in ("style.css", "app.js", "demo.js"):
        shutil.copyfile(web / name, out / name)
    (out / ".nojekyll").write_text("", encoding="utf-8")
    (out / "README.md").write_text(README.format(start=iso(t0)[:10], end=iso(t1)[:10]), encoding="utf-8")
    print(f"Demo scritta in {out}: {total / 1e6:.1f} MB di dati, {len(steps)} passi per strumento")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
