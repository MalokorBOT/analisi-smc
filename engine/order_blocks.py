"""Order Block: ultima candela contraria prima dell'impulso che produce un BOS/CHoCH.

Caso bullish (bearish speculare):
  1. evento rialzista alla candela b; l = minimo della gamba (origin_idx dell'evento)
  2. ampiezza H[b] - L[l] >= min_impulse_atr * ATR[b]
  3. o = ultima candela ribassista con indice <= l, cercando indietro al massimo max_lookback candele
  4. zona [L[o], H[o]]
  5. confluenza OB+FVG: l'impulso ha creato un FVG (candela centrale in (o, b], non a cavallo di gap)

Nota: l'FVG sta tra l'OB e il prezzo, quindi viene riempito per forza prima che il prezzo
tocchi l'OB. La confluenza è perciò una proprietà dell'impulso, non dello stato dell'FVG.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .fvg import FVG
from .structure import StructureEvent
from .tfdata import NEVER, TFData, epoch_s, first_true


@dataclass
class OrderBlock:
    id: str
    tf: str
    direction: str
    idx: int
    ts: int
    top: float
    bottom: float
    event_id: str
    confirmed_idx: int
    confirmed_at: int
    fvg_ids: list = field(default_factory=list)
    confluence_at: int = NEVER      # da quando la confluenza OB+FVG è nota
    touched_at: int = NEVER         # primo ritorno del prezzo nella zona (TF base)
    invalidated_at: int = NEVER     # chiusura del TF dell'OB oltre la zona

    def status(self, t: int) -> str:
        if self.invalidated_at <= t:
            return "INVALIDATO"
        return "MITIGATO" if self.touched_at <= t else "FRESCO"


def detect_order_blocks(d: TFData, base: TFData, events: list[StructureEvent], fvgs: list[FVG],
                        min_impulse_atr: float = 1.5, max_lookback: int = 3, zone: str = "full",
                        exclude_across_gap: bool = True) -> list[OrderBlock]:
    out: list[OrderBlock] = []
    seen: set = set()
    n, nb = len(d), len(base)
    for ev in events:
        b, lidx = ev.idx, ev.origin_idx
        bull = ev.direction == "BULL"
        a = d.atr[b]
        if np.isnan(a):
            continue
        amp = d.h[b] - d.l[lidx] if bull else d.h[lidx] - d.l[b]
        if amp < min_impulse_atr * a:
            continue
        o = None
        for q in range(lidx, max(lidx - max_lookback, 0) - 1, -1):
            if (d.c[q] < d.o[q]) if bull else (d.c[q] > d.o[q]):
                o = q
                break
        if o is None or (ev.direction, o) in seen:
            continue
        seen.add((ev.direction, o))
        top, bottom = float(d.h[o]), float(d.l[o])
        if zone == "body":
            if bull:
                top = float(d.o[o])
            else:
                bottom = float(d.o[o])
        ob = OrderBlock(f"ob_{d.tf}_{epoch_s(d.ts[o])}", d.tf, ev.direction, o, int(d.ts[o]), top, bottom,
                        ev.id, b, int(d.ct[b]))
        for f in fvgs:
            if f.direction == ev.direction and o < f.idx <= b and not (exclude_across_gap and f.across_gap):
                ob.fvg_ids.append(f.id)
                ob.confluence_at = min(ob.confluence_at, max(f.confirmed_at, ob.confirmed_at))
        b0 = base.idx_from(ob.confirmed_at)
        if bull:
            ti = first_true(lambda a_, b_: base.l[a_:b_] <= top, b0, nb)
            ii = first_true(lambda a_, b_: d.c[a_:b_] < bottom, b + 1, n)
        else:
            ti = first_true(lambda a_, b_: base.h[a_:b_] >= bottom, b0, nb)
            ii = first_true(lambda a_, b_: d.c[a_:b_] > top, b + 1, n)
        if ti >= 0:
            ob.touched_at = int(base.ct[ti])
        if ii >= 0:
            ob.invalidated_at = int(d.ct[ii])
        out.append(ob)
    return out
