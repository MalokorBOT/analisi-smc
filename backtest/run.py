"""Backtest da riga di comando.

  python -m backtest.run --csv data/EURUSD_5m.csv --feed dukascopy_csv --symbol EURUSD --calendar data/cal.csv
  python -m backtest.run --csv data/EURUSD_5m.csv --feed dukascopy_csv --symbol EURUSD --no-news-filter

Il filtro news va scelto in modo esplicito: con --calendar viene applicato, con --no-news-filter
viene disattivato e il report lo dichiara. Senza nessuno dei due il comando si ferma.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from connectors.calendar import load_calendar
from connectors.loader import load_candles
from engine.context import build_context
from .runner import run


def _table(summary: dict) -> str:
    head = f"{'strat':<6}{'campione':<10}{'trade':>6}{'win%':>7}{'exp R':>8}{'PF':>7}{'maxDD R':>9}{'tot R':>8}"
    lines = [head, "-" * len(head)]
    for name, blocks in summary["strategies"].items():
        for label, key in (("tutto", "all"), ("IS", "in_sample"), ("OOS", "out_of_sample")):
            m = blocks[key]
            if not m.get("trades"):
                lines.append(f"{name:<6}{label:<10}{0:>6}")
                continue
            pf = "-" if m["profit_factor"] is None else f"{m['profit_factor']:.2f}"
            lines.append(f"{name:<6}{label:<10}{m['trades']:>6}{m['win_rate_pct']:>7.1f}{m['expectancy_r']:>8.3f}"
                         f"{pf:>7}{m['max_drawdown_r']:>9.2f}{m['total_r']:>8.2f}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Backtest delle strategie A, B, D")
    ap.add_argument("--csv", required=True)
    ap.add_argument("--feed", default="dukascopy_csv")
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--calendar", default=None, help="CSV: datetime_utc,currency,impact,title")
    ap.add_argument("--no-news-filter", action="store_true")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--out", default="reports")
    args = ap.parse_args(argv)
    if not args.calendar and not args.no_news_filter:
        print("Scegli il filtro news: --calendar <file.csv> oppure --no-news-filter.\n"
              "Senza calendario lo stato news è DATI_ASSENTI e nessun trade verrebbe eseguito.", file=sys.stderr)
        return 2

    df, meta, instrument, quality = load_candles(args.csv, args.feed, args.symbol, start_utc=args.start, end_utc=args.end)
    print(f"Candele {meta['base_tf']}: {len(df)}  |  qualità: {quality}")
    ctx = build_context(df, args.symbol, instrument=instrument, feed=meta, quality=quality)
    cal = load_calendar(args.calendar) if args.calendar else None
    trades, summary = run(ctx, cal, "ignore" if args.no_news_filter else "enforce")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    trades.to_csv(out / f"{args.symbol}_trades.csv", index=False)
    (out / f"{args.symbol}_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Periodo: {summary['period']['from']} -> {summary['period']['to']}  |  news: {summary['news_filter']}"
          f"  |  spread: {summary['spread']}")
    for name, f in summary["funnel"].items():
        print(f"  {name}: innescati {f['setup_innescati']}, confermati {f['confermati_ltf']}, "
              f"eseguiti {f['trade_eseguiti']}")
    print(_table(summary))
    print(f"File: {out / (args.symbol + '_trades.csv')}, {out / (args.symbol + '_summary.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
