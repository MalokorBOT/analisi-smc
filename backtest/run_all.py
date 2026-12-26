"""Backtest su più strumenti con riepilogo complessivo per strategia.

  python -m backtest.run_all --symbols EURUSD GBPUSD NAS100 US30 --no-news-filter

Legge data/<SIMBOLO>_5m.csv, scrive reports/<SIMBOLO>_trades.csv, reports/<SIMBOLO>_summary.json
e reports/all_summary.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from connectors.calendar import load_calendar
from connectors.loader import load_candles
from engine.context import build_context
from .metrics import report
from .run import _table
from .runner import run

ROOT = Path(__file__).resolve().parent.parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Backtest su più strumenti")
    ap.add_argument("--symbols", nargs="+", required=True)
    ap.add_argument("--feed", default="dukascopy_csv")
    ap.add_argument("--calendar", default=None)
    ap.add_argument("--no-news-filter", action="store_true")
    ap.add_argument("--out", default="reports")
    args = ap.parse_args(argv)
    if not args.calendar and not args.no_news_filter:
        print("Scegli il filtro news: --calendar <file.csv> oppure --no-news-filter.", file=sys.stderr)
        return 2
    cal = load_calendar(args.calendar) if args.calendar else None
    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    all_trades, summaries = [], {}
    for symbol in args.symbols:
        df, meta, instrument, quality = load_candles(str(ROOT / "data" / f"{symbol}_5m.csv"), args.feed, symbol)
        ctx = build_context(df, symbol, instrument=instrument, feed=meta, quality=quality)
        trades, summary = run(ctx, cal, "ignore" if args.no_news_filter else "enforce")
        trades.insert(0, "symbol", symbol)
        trades.to_csv(out / f"{symbol}_trades.csv", index=False)
        (out / f"{symbol}_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        all_trades.append(trades)
        summaries[symbol] = summary
        print(f"\n=== {symbol}  {summary['period']['from']} -> {summary['period']['to']}  "
              f"({summary['candles_base']} candele, spread {summary['spread']}, news {summary['news_filter']})")
        for name, f in summary["funnel"].items():
            print(f"  {name}: innescati {f['setup_innescati']}, confermati {f['confermati_ltf']}, "
                  f"eseguiti {f['trade_eseguiti']}, filtri {f['scartati_filtri']}")
        print(_table(summary))
    merged = pd.concat(all_trades, ignore_index=True).sort_values("entry_time", kind="stable")   # drawdown in ordine di tempo
    total = {"strategies": report(merged)}
    (out / "all_summary.json").write_text(json.dumps({"total": total, "by_symbol": summaries}, indent=2,
                                                     ensure_ascii=False), encoding="utf-8")
    print("\n=== TUTTI GLI STRUMENTI")
    print(_table(total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
