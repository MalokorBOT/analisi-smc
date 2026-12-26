"""Elementi comuni alle strategie: ciclo di vita di un setup, conferma LTF, target.

Un Setup ha tempi espliciti (armato, annullato, confermato): lo stato a un istante T
si ricava confrontando T con quei tempi, quindi backtest e snapshot usano gli stessi oggetti.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..context import Context
from ..dealing_range import range_at
from ..tfdata import NEVER, tf_ns

CONFIRM_TYPES = ("CHoCH", "MSS")


@dataclass
class Setup:
    id: str
    strategy: str
    direction: str                 # "LONG" | "SHORT"
    armed_at: int
    expires_at: int
    poi_ids: list
    pre_rules: list                # [(regola, riferimento)] vere al momento dell'innesco
    confirm_rule: str = "conferma_ltf"
    cancelled_at: int = NEVER
    cancel_reason: str | None = None
    confirmed_at: int = NEVER
    confirm_ref: str | None = None
    entry_idx: int = -1
    entry: float | None = None
    stop: float | None = None
    target: float | None = None
    target_ref: str | None = None
    rr: float | None = None
    rr_ok: bool = False
    reject_reason: str | None = None
    meta: dict = field(default_factory=dict)

    def state_at(self, t: int) -> str | None:
        """None = non visibile a t; "IN_ATTESA" = manca la conferma; "CONFERMATO" = conferma arrivata a t."""
        if t < self.armed_at or self.cancelled_at <= t:
            return None
        if self.confirmed_at <= t:
            return "CONFERMATO" if self.confirmed_at == t else None
        return "IN_ATTESA" if t < self.expires_at else None

    def cancel(self, t: int, reason: str) -> None:
        self.cancelled_at, self.cancel_reason = int(t), reason
        self.confirmed_at = NEVER


def ltf_confirmation(ctx: Context, tfs: list[str], direction: str, t_after: int, t_base: int, window: int,
                     pred=None):
    """Primo CHoCH/MSS nella direzione data con conferma in (t_after, t_base + window * TF]."""
    best = None
    for tf in tfs:
        st = ctx.structure[tf]
        lim = t_base + window * tf_ns(tf)
        i = int(np.searchsorted(st.conf_times, t_after, "right"))
        while i < len(st.events) and st.conf_times[i] <= lim:
            ev = st.events[i]
            if ev.direction == direction and ev.type in CONFIRM_TYPES and (pred is None or pred(ev, tf)):
                if best is None or ev.confirmed_at < best.confirmed_at:
                    best = ev
                break
            i += 1
    return best


def confirm_deadline(tfs: list[str], t_base: int, window: int) -> int:
    return t_base + window * max(tf_ns(tf) for tf in tfs)


def entry_at(ctx: Context, t: int):
    """(indice, prezzo) della candela base che chiude esattamente a t, altrimenti None."""
    j = ctx.base.idx_asof(t)
    if j < 0 or ctx.base.ct[j] != t:
        return None
    return j, float(ctx.base.c[j])


def atr_asof(ctx: Context, tf: str, t: int) -> float:
    d = ctx.tfs[tf]
    j = d.idx_asof(t)
    return float(d.atr[j]) if j >= 0 else float("nan")


def trend_asof(ctx: Context, tf: str, t: int) -> int:
    d = ctx.tfs[tf]
    j = d.idx_asof(t)
    return int(ctx.structure[tf].trend[j]) if j >= 0 else 0


def pick_target(ctx: Context, direction: str, entry: float, risk: float, t: int, min_rr: float):
    """Liquidità opposta più vicina che garantisce almeno min_rr. Restituisce (prezzo, id, rr) o None."""
    lt = ctx.level_table
    sign = 1 if direction == "LONG" else -1
    m = lt.active(t) & (lt.pierced > t) & (lt.side == sign) & ((lt.price - entry) * sign > 0)
    cands = [(float(lt.price[i]), lt.levels[i].id) for i in np.flatnonzero(m)]
    dr = ctx.cfg["dealing_range"]
    rng = range_at(ctx.tfs[dr["tf"]], ctx.structure[dr["tf"]], t, dr)
    if rng:
        edge = rng["high"] if sign == 1 else rng["low"]
        if (edge - entry) * sign > 0:
            cands.append((float(edge), f"range_{dr['tf']}_{'high' if sign == 1 else 'low'}"))
    for price, ref in sorted(cands, key=lambda x: abs(x[0] - entry)):
        rr = abs(price - entry) / risk
        if rr >= min_rr:
            return price, ref, rr
    return None
