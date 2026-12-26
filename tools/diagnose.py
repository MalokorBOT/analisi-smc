"""Diagnosi delle strategie: base contro una variante per strategia.

  python tools/diagnose.py --symbols EURUSD GBPUSD NAS100 US30

Metodo: le varianti sono dichiarate prima (VARIANTS). Si guarda il 70% in-sample per capire
dove la strategia perde e se la variante aiuta; il 30% finale si legge una volta sola, come verifica.
Il filtro news è disattivato (manca lo storico del calendario): è dichiarato nell'output.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backtest.runner import run  # noqa: E402
from connectors.loader import load_candles  # noqa: E402
from engine.config import load_config  # noqa: E402
from engine.context import build_context  # noqa: E402

HTF_LEVELS = ["PDH", "PDL", "EQH:1H", "EQL:1H", "EQH:4H", "EQL:4H", "OB"]
VARIANTS = {
    "A": ("target fisso 2R", {"strategies": {"A": {"target_mode": "fixed", "fixed_rr": 2.0}}}),
    "B": ("box <= 3 ATR", {"strategies": {"B": {"box_max_width_atr": 3.0}}}),
    "D": ("solo livelli HTF", {"strategies": {"D": {"allowed_levels": HTF_LEVELS}}}),
}
CLOSED = ["TP", "SL", "SL_GAP", "TIMEOUT"]


def stats(df: pd.DataFrame) -> dict:
    r = df.sort_values("entry_time", kind="stable")["r"].to_numpy(dtype="float64")
    n = int(r.size)
    if n == 0:
        return {"trade": 0}
    eq = np.concatenate([[0.0], np.cumsum(r)])
    loss = float(-r[r <= 0].sum())
    return {
        "trade": n, "win_pct": round(100 * float((r > 0).mean()), 1), "exp_r": round(float(r.mean()), 3),
        "err_r": round(float(r.std(ddof=1) / np.sqrt(n)), 3) if n > 1 else None,   # errore standard della media
        "pf": round(float(r[r > 0].sum()) / loss, 2) if loss > 0 else None,
        "max_dd_r": round(float((np.maximum.accumulate(eq) - eq).max()), 1), "tot_r": round(float(r.sum()), 1),
    }


def line(label: str, s: dict) -> str:
    if not s.get("trade"):
        return f"  {label:<26}{0:>6}"
    err = "-" if s["err_r"] is None else f"{s['err_r']:.3f}"
    pf = "-" if s["pf"] is None else f"{s['pf']:.2f}"
    return (f"  {label:<26}{s['trade']:>6}{s['win_pct']:>7.1f}{s['exp_r']:>8.3f}{err:>8}{pf:>7}"
            f"{s['max_dd_r']:>8.1f}{s['tot_r']:>8.1f}")


HEAD = f"  {'':<26}{'trade':>6}{'win%':>7}{'exp R':>8}{'+/-':>8}{'PF':>7}{'maxDD':>8}{'tot R':>8}"


def level_class(poi: str) -> str:
    """Classe del primo livello toccato dalla doji (secondo elemento di poi)."""
    parts = str(poi).split(";")
    if len(parts) < 2:
        return "?"
    p = parts[1].split("_")
    if p[0] == "ob":
        return f"OB {p[1]}"
    if p[1] in ("EQH", "EQL"):
        return f"EQ {p[2]}"
    if p[1] in ("PDH", "PDL"):
        return "PDH/PDL"
    return f"sessione {p[1]}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="+", required=True)
    ap.add_argument("--feed", default="dukascopy_csv")
    args = ap.parse_args(argv)

    base_cfg = load_config()
    frames = []
    for symbol in args.symbols:
        df, meta, instrument, quality = load_candles(str(ROOT / "data" / f"{symbol}_5m.csv"), args.feed, symbol)
        ctx = build_context(df, symbol, base_cfg, instrument, meta, quality)
        trades, _ = run(ctx, None, "ignore")
        trades["symbol"], trades["variant"] = symbol, "base"
        frames.append(trades)
        for strat, (_, override) in VARIANTS.items():
            ctx.cfg = load_config(override)        # cambiano solo i parametri di strategia: il contesto resta valido
            t, _ = run(ctx, None, "ignore")
            t = t[t["strategy"] == strat].copy()
            t["symbol"], t["variant"] = symbol, "variante"
            frames.append(t)
        ctx.cfg = base_cfg
        print(f"{symbol}: fatto", flush=True)

    allt = pd.concat(frames, ignore_index=True)
    done = allt[allt["outcome"].isin(CLOSED)]
    out: dict = {}

    def block(sample: str, title: str) -> None:
        print(f"\n===== {title} =====")
        for strat, (name, _) in VARIANTS.items():
            print(f"\nStrategia {strat}  (variante: {name})\n{HEAD}")
            for variant in ("base", "variante"):
                sel = done[(done["strategy"] == strat) & (done["variant"] == variant) & (done["sample"] == sample)]
                s = stats(sel)
                out.setdefault(strat, {}).setdefault(sample, {})[variant] = s
                print(line(f"{variant} - tutti", s))
                for symbol in args.symbols:
                    print(line(f"{variant} - {symbol}", stats(sel[sel["symbol"] == symbol])))

    block("IS", "IN-SAMPLE (primo 70%)")

    is_base = done[(done["variant"] == "base") & (done["sample"] == "IS")]
    print("\n--- Dettagli in-sample della versione base ---")
    print(f"\nD per tipo di livello toccato\n{HEAD}")
    d = is_base[is_base["strategy"] == "D"].assign(cls=lambda x: x["poi"].map(level_class))
    for cls, g in sorted(d.groupby("cls"), key=lambda kv: -len(kv[1])):
        print(line(cls, stats(g)))
    print(f"\nD per timeframe della doji\n{HEAD}")
    for tf, g in d.assign(tf=d["id"].str.split("_").str[2]).groupby("tf"):
        print(line(f"doji {tf}", stats(g)))
    for strat in ("A", "B"):
        g = is_base[is_base["strategy"] == strat]
        print(f"\n{strat} esiti: {g['outcome'].value_counts().to_dict()}  |  R:R pianificato mediano {g['rr_planned'].median():.2f}"
              f"  |  durata mediana {g['hold_candles'].median():.0f} candele")
        print(f"{strat} per sessione\n{HEAD}")
        for sess, gg in g.groupby("session"):
            print(line(sess, stats(gg)))

    block("OOS", "VERIFICA FUORI CAMPIONE (ultimo 30%, letto una volta)")

    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "diagnosis.json").write_text(json.dumps(
        {"news_filter": "NON_APPLICATO", "variants": {k: v[0] for k, v in VARIANTS.items()}, "results": out},
        indent=2, ensure_ascii=False), encoding="utf-8")
    allt.to_csv(ROOT / "reports" / "diagnosis_trades.csv", index=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
