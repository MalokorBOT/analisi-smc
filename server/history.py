"""Statistiche storiche delle strategie, lette dai file dei trade prodotti dal backtest.

Servono a mostrare accanto a ogni setup come è andata quella regola sui dati reali.
Nessun numero è scritto a mano: se i file mancano, la statistica risulta assente.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

CLOSED = ("TP", "SL", "SL_GAP", "TIMEOUT")


def strategy_stats(reports_dir: Path, symbols: list[str]) -> dict:
    frames = []
    for s in symbols:                                   # backtest base, un file per strumento
        p = reports_dir / f"{s}_trades.csv"
        if p.exists():
            frames.append(pd.read_csv(p))
    for p in sorted(reports_dir.glob("verify_*_trades.csv")):   # altri periodi: solo la versione base
        t = pd.read_csv(p)
        frames.append(t[t["variant"] == "base"])
    if not frames:
        return {}
    t = pd.concat(frames, ignore_index=True)
    t = t[t["outcome"].isin(CLOSED)]
    out = {}
    for strat, g in t.groupby("strategy"):
        r = g["r"].to_numpy(dtype="float64")
        years = pd.to_datetime(g["entry_time"], utc=True, format="ISO8601").dt.year
        out[str(strat)] = {
            "label": "SPERIMENTALE", "trades": int(r.size), "win_pct": round(100 * float((r > 0).mean()), 1),
            "expectancy_r": round(float(r.mean()), 3),
            "std_err_r": round(float(r.std(ddof=1) / np.sqrt(r.size)), 3) if r.size > 1 else None,
            "period": f"{int(years.min())}–{int(years.max())}", "news_filter": "NON_APPLICATO",
        }
    return out
