"""Kill-switch: mercato chiuso/rollover, spread anomalo, gap in apertura.

Ogni array è riferito alla chiusura della candela base j (il momento in cui si decide).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from normalizers.sessions import market_closed, ny_wall_ns
from .tfdata import TFData, tf_ns

SPREAD_NA, SPREAD_OK, SPREAD_BLOCK = -1, 0, 1


@dataclass
class KillState:
    closed: np.ndarray        # bool
    spread: np.ndarray        # int8: -1 non disponibile, 0 ok, 1 blocco
    gap: np.ndarray           # bool

    def reasons(self, j: int) -> list[str]:
        out = []
        if self.closed[j]:
            out.append("MERCATO_CHIUSO")
        if self.spread[j] == SPREAD_BLOCK:
            out.append("SPREAD_ANOMALO")
        if self.gap[j]:
            out.append("GAP_APERTURA")
        return out

    def blocked(self) -> np.ndarray:
        return self.closed | (self.spread == SPREAD_BLOCK) | self.gap


def compute(base: TFData, ref: TFData, cfg: dict, spread_typical: float | None) -> KillState:
    n = len(base)
    closed = market_closed(ny_wall_ns(base.ct)) if n else np.zeros(0, dtype=bool)
    spread = np.full(n, SPREAD_NA, dtype="int8")
    if spread_typical:
        have = ~np.isnan(base.spread)
        spread[have] = np.where(base.spread[have] > cfg["spread_mult"] * spread_typical, SPREAD_BLOCK, SPREAD_OK)
    gap = np.zeros(n, dtype=bool)
    step, hold = tf_ns(base.tf), int(cfg["gap_block_candles"])
    for j in np.flatnonzero(np.diff(base.ts) > step) + 1:
        r = ref.idx_asof(int(base.ts[j]))
        a = ref.atr[r] if r >= 0 else np.nan
        if not np.isnan(a) and abs(base.o[j] - base.c[j - 1]) > cfg["gap_atr"] * a:
            gap[j:j + hold] = True
    return KillState(closed, spread, gap)
