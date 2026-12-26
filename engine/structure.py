"""Struttura di mercato: BOS, CHoCH, MSS e stato del trend, candela per candela.

Regole:
- Una rottura vale solo con CHIUSURA oltre il livello (la sola shadow non conta).
- BOS   = chiusura oltre lo swing di riferimento nella direzione del trend.
          In trend lo swing di riferimento è il più estremo non ancora rotto.
- CHoCH = chiusura oltre il livello protetto, cioè l'estremo da cui è partita
          la gamba che ha prodotto l'ultima rottura. Il trend si inverte.
- MSS   = CHoCH con displacement: candela di rottura con range >= k*ATR oppure
          FVG creato nella gamba.
Per ogni candela restano disponibili trend e dealing range (livello protetto + estremo corrente).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .fvg import FVG
from .swings import Swing
from .tfdata import TFData, epoch_s


@dataclass
class StructureEvent:
    id: str
    tf: str
    type: str            # "BOS" | "CHoCH" | "MSS"
    direction: str       # "BULL" | "BEAR"
    idx: int             # candela di rottura
    ts: int
    confirmed_at: int
    price: float         # livello rotto
    broken_idx: int      # candela dello swing rotto
    origin_idx: int      # estremo da cui parte la gamba
    origin_price: float
    displacement: bool


@dataclass
class Structure:
    tf: str
    events: list[StructureEvent]
    trend: np.ndarray        # +1 BULL, -1 BEAR, 0 non definito
    range_high: np.ndarray
    range_low: np.ndarray
    conf_times: np.ndarray = field(default=None)

    def __post_init__(self):
        self.conf_times = np.array([e.confirmed_at for e in self.events], dtype="int64")

    def last_event(self, t: int) -> StructureEvent | None:
        i = int(np.searchsorted(self.conf_times, t, side="right")) - 1
        return self.events[i] if i >= 0 else None


def detect_structure(d: TFData, swings: list[Swing], displacement_atr: float = 1.5,
                     fvgs: list[FVG] = ()) -> Structure:
    n = len(d)
    trend = np.zeros(n, dtype="int8")
    rh = np.full(n, np.nan)
    rl = np.full(n, np.nan)
    by_conf: dict[int, list[Swing]] = {}
    for s in swings:
        by_conf.setdefault(s.confirmed_idx, []).append(s)
    mids = {
        1: np.array(sorted(f.idx for f in fvgs if f.direction == "BULL"), dtype="int64"),
        -1: np.array(sorted(f.idx for f in fvgs if f.direction == "BEAR"), dtype="int64"),
    }
    h, l, c, atr = d.h, d.l, d.c, d.atr
    events: list[StructureEvent] = []
    tr = 0
    ref_h: Swing | None = None
    ref_l: Swing | None = None
    prot, prot_idx, ext = np.nan, -1, np.nan

    for j in range(n):
        for s in by_conf.get(j, ()):
            if s.kind == "H":
                if not (tr == 1 and ref_h is not None and s.price <= ref_h.price):
                    ref_h = s
            elif not (tr == -1 and ref_l is not None and s.price >= ref_l.price):
                ref_l = s

        cj = c[j]
        hit = None
        if tr >= 0 and ref_h is not None and cj > ref_h.price:
            hit = ("BOS", 1, ref_h.price, ref_h.idx)
        elif tr <= 0 and ref_l is not None and cj < ref_l.price:
            hit = ("BOS", -1, ref_l.price, ref_l.idx)
        elif tr == 1 and cj < prot:
            hit = ("CHoCH", -1, prot, prot_idx)
        elif tr == -1 and cj > prot:
            hit = ("CHoCH", 1, prot, prot_idx)

        if hit is not None:
            typ, dr, price, sidx = hit
            if dr == 1:
                o_idx = sidx + int(np.argmin(l[sidx:j + 1]))
                o_price = float(l[o_idx])
                ext = float(h[o_idx:j + 1].max())
            else:
                o_idx = sidx + int(np.argmax(h[sidx:j + 1]))
                o_price = float(h[o_idx])
                ext = float(l[o_idx:j + 1].min())
            a = atr[j]
            disp = bool(not np.isnan(a) and (h[j] - l[j]) >= displacement_atr * a)
            m = mids[dr]
            if not disp and m.size:   # FVG con candela centrale in (origine, j-1]: già confermato a j
                disp = bool(np.searchsorted(m, j - 1, "right") > np.searchsorted(m, o_idx, "right"))
            if typ == "CHoCH" and disp:
                typ = "MSS"
            events.append(StructureEvent(
                f"evt_{d.tf}_{epoch_s(d.ts[j])}", d.tf, typ, "BULL" if dr == 1 else "BEAR", j, int(d.ts[j]),
                int(d.ct[j]), float(price), int(sidx), int(o_idx), o_price, disp))
            tr, prot, prot_idx = dr, o_price, o_idx
            if dr == 1:
                if ref_h is not None and cj > ref_h.price:
                    ref_h = None
            elif ref_l is not None and cj < ref_l.price:
                ref_l = None
        elif tr == 1:
            ext = max(ext, float(h[j]))
        elif tr == -1:
            ext = min(ext, float(l[j]))

        trend[j] = tr
        if tr == 1:
            rl[j], rh[j] = prot, ext
        elif tr == -1:
            rh[j], rl[j] = prot, ext
    return Structure(d.tf, events, trend, rh, rl)
