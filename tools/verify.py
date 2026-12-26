"""Verifica su dati mai guardati di due varianti dichiarate PRIMA di vedere i risultati.

  python tools/verify.py --data-dir data/2021_2023 --symbols EURUSD GBPUSD NAS100 US30

Dichiarazione (2026-12-25, prima di scaricare il periodo 2021-2023):
  A: target fisso a 2R al posto della liquidità opposta.
  D: doji solo su massimi/minimi della sessione asiatica e su PDH/PDL.
Criterio, sul totale dei 4 strumenti e sull'intero periodo:
  CONFERMATA      expectancy > 0, almeno 2 errori standard sopra lo zero, almeno 100 trade
  INDIZIO DEBOLE  expectancy > 0 ma sotto quella soglia
  RESPINTA        expectancy <= 0
Si lancia una volta sola: dopo, questo periodo non vale più come verifica.
Il filtro news è disattivato (manca lo storico del calendario).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backtest.runner import run  # noqa: E402
from connectors.loader import load_candles  # noqa: E402
from engine.config import load_config  # noqa: E402
from engine.context import build_context  # noqa: E402
from tools.diagnose import CLOSED, HEAD, line, stats  # noqa: E402

VARIANTS = {
    "A": ("target fisso 2R", {"strategies": {"A": {"target_mode": "fixed", "fixed_rr": 2.0}}}),
    "D": ("solo Asia e PDH/PDL", {"strategies": {"D": {"allowed_levels": ["ASIA_H", "ASIA_L", "PDH", "PDL"]}}}),
}


def verdict(s: dict) -> str:
    if not s.get("trade") or s["exp_r"] <= 0:
        return "RESPINTA"
    if s["trade"] >= 100 and s["err_r"] and s["exp_r"] >= 2 * s["err_r"]:
        return "CONFERMATA"
    return "INDIZIO DEBOLE"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--symbols", nargs="+", required=True)
    ap.add_argument("--feed", default="dukascopy_csv")
    args = ap.parse_args(argv)

    base_cfg = load_config()
    frames = []
    for symbol in args.symbols:
        df, meta, instrument, quality = load_candles(str(ROOT / args.data_dir / f"{symbol}_5m.csv"), args.feed, symbol)
        ctx = build_context(df, symbol, base_cfg, instrument, meta, quality)
        t, _ = run(ctx, None, "ignore")
        t["symbol"], t["variant"] = symbol, "base"
        frames.append(t[t["strategy"].isin(list(VARIANTS))])
        for strat, (_, override) in VARIANTS.items():
            ctx.cfg = load_config(override)
            t, _ = run(ctx, None, "ignore")
            t = t[t["strategy"] == strat].copy()
            t["symbol"], t["variant"] = symbol, "variante"
            frames.append(t)
        ctx.cfg = base_cfg
        print(f"{symbol}: {len(df)} candele, {df.index[0]} -> {df.index[-1]}", flush=True)

    allt = pd.concat(frames, ignore_index=True)
    done = allt[allt["outcome"].isin(CLOSED)]
    out: dict = {}
    for strat, (name, _) in VARIANTS.items():
        print(f"\nStrategia {strat}  (variante: {name})\n{HEAD}")
        for variant in ("base", "variante"):
            sel = done[(done["strategy"] == strat) & (done["variant"] == variant)]
            s = stats(sel)
            out.setdefault(strat, {})[variant] = s
            print(line(f"{variant} - tutti", s))
            for symbol in args.symbols:
                print(line(f"{variant} - {symbol}", stats(sel[sel["symbol"] == symbol])))
            if variant == "variante":
                years = pd.to_datetime(sel["entry_time"], utc=True, format="ISO8601").dt.year
                for y, g in sel.groupby(years):
                    print(line(f"variante - anno {y}", stats(g)))
        out[strat]["esito"] = verdict(out[strat]["variante"])
        print(f"  ESITO {strat}: {out[strat]['esito']}")

    (ROOT / "reports").mkdir(exist_ok=True)
    tag = Path(args.data_dir).name
    (ROOT / "reports" / f"verify_{tag}.json").write_text(json.dumps(
        {"data_dir": args.data_dir, "news_filter": "NON_APPLICATO",
         "variants": {k: v[0] for k, v in VARIANTS.items()}, "results": out}, indent=2, ensure_ascii=False), encoding="utf-8")
    allt.to_csv(ROOT / "reports" / f"verify_{tag}_trades.csv", index=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
