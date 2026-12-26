"""Dealing range e classificazione Premium / Equilibrium / Discount."""
from __future__ import annotations

import numpy as np

from .structure import Structure
from .tfdata import TFData


def classify(pos: float, discount_max: float, premium_min: float) -> str:
    if pos < discount_max:
        return "DISCOUNT"
    if pos > premium_min:
        return "PREMIUM"
    return "EQUILIBRIUM"


def range_at(d: TFData, st: Structure, t: int, cfg: dict) -> dict | None:
    """Range al tempo t: livello protetto + estremo corrente della gamba (solo candele chiuse)."""
    j = d.idx_asof(t)
    if j < 0 or st.trend[j] == 0:
        return None
    hi, lo, a = float(st.range_high[j]), float(st.range_low[j]), d.atr[j]
    if np.isnan(hi) or np.isnan(lo) or hi <= lo:
        return None
    valid = bool(not np.isnan(a) and (hi - lo) >= cfg["min_width_atr"] * a)
    return {"high": hi, "low": lo, "eq": (hi + lo) / 2, "valid": valid, "trend": int(st.trend[j])}


def position(rng: dict, price: float) -> float:
    return (price - rng["low"]) / (rng["high"] - rng["low"])


def zone_of(rng: dict, price: float, cfg: dict) -> str:
    return classify(position(rng, price), cfg["discount_max"], cfg["premium_min"])
