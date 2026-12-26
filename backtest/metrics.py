"""Metriche di un insieme di trade chiusi, espresse in R."""
from __future__ import annotations

import numpy as np
import pandas as pd


def summarize(r: np.ndarray) -> dict:
    r = np.asarray(r, dtype="float64")
    n = int(r.size)
    if n == 0:
        return {"trades": 0}
    wins, losses = r[r > 0], r[r <= 0]
    eq = np.cumsum(r)
    dd = float((np.maximum.accumulate(np.concatenate([[0.0], eq])) - np.concatenate([[0.0], eq])).max())
    gross_loss = float(-losses.sum())
    return {
        "trades": n,
        "win_rate_pct": round(100 * wins.size / n, 1),
        "expectancy_r": round(float(r.mean()), 3),
        "total_r": round(float(r.sum()), 2),
        "profit_factor": round(float(wins.sum()) / gross_loss, 2) if gross_loss > 0 else None,
        "avg_win_r": round(float(wins.mean()), 2) if wins.size else None,
        "avg_loss_r": round(float(losses.mean()), 2) if losses.size else None,
        "max_drawdown_r": round(dd, 2),
    }


def breakeven_win_rate(avg_win: float | None, avg_loss: float | None) -> float | None:
    """Win rate di pareggio dati guadagno medio e perdita media reali (costi inclusi)."""
    if not avg_win or avg_loss is None or avg_loss >= 0:
        return None
    return round(100 * (-avg_loss) / (avg_win - avg_loss), 1)


def report(trades: pd.DataFrame) -> dict:
    """Riepilogo per strategia: totale, in-sample, out-of-sample, per sessione e per direzione."""
    out: dict = {}
    closed = trades[trades["outcome"].isin(["TP", "SL", "SL_GAP", "TIMEOUT"])] if len(trades) else trades
    for name, g in closed.groupby("strategy") if len(closed) else ():
        tot = summarize(g["r"].to_numpy())
        tot["breakeven_win_rate_pct"] = breakeven_win_rate(tot.get("avg_win_r"), tot.get("avg_loss_r"))
        out[name] = {
            "all": tot,
            "in_sample": summarize(g.loc[g["sample"] == "IS", "r"].to_numpy()),
            "out_of_sample": summarize(g.loc[g["sample"] == "OOS", "r"].to_numpy()),
            "by_session": {k: summarize(v["r"].to_numpy()) for k, v in g.groupby("session")},
            "by_direction": {k: summarize(v["r"].to_numpy()) for k, v in g.groupby("direction")},
            "outcomes": {k: int(v) for k, v in g["outcome"].value_counts().items()},
        }
    return out
