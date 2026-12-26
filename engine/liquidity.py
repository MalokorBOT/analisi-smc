"""Livelli di liquidità: EQH/EQL, PDH/PDL, massimi e minimi di sessione.

Stato di un livello nel tempo:
  pierced_at  prima candela base con shadow oltre il livello          -> SWEPT
  broken_at   prima chiusura del TF `break_tf` oltre il livello       -> ROTTA
Un livello è attivo tra confirmed_at ed expires_at, finché non è ROTTA.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from normalizers.sessions import DAY, HOUR, in_hours, ny_offset_ns, wall_hour, wall_weekday
from .swings import raw_fractals
from .tfdata import NEVER, TFData, epoch_s, first_true


@dataclass
class Level:
    id: str
    type: str            # EQH, EQL, PDH, PDL, ASIA_H, ASIA_L, LONDON_H, ...
    tf: str
    side: str            # "HIGH" (liquidità sopra) | "LOW" (liquidità sotto)
    price: float
    formed_at: int
    confirmed_at: int
    expires_at: int = NEVER
    pierced_at: int = NEVER
    broken_at: int = NEVER

    def status(self, t: int) -> str:
        if self.broken_at <= t:
            return "ROTTA"
        return "SWEPT" if self.pierced_at <= t else "INTATTA"

    def active(self, t: int) -> bool:
        return self.confirmed_at <= t < self.expires_at and self.broken_at > t


def _set_times(lv: Level, base: TFData, brk: TFData) -> None:
    b0, k0 = base.idx_from(lv.confirmed_at), brk.idx_from(lv.confirmed_at)
    b1 = len(base) if lv.expires_at == NEVER else base.idx_from(lv.expires_at)
    k1 = len(brk) if lv.expires_at == NEVER else brk.idx_from(lv.expires_at)
    p = lv.price
    if lv.side == "HIGH":
        pi = first_true(lambda a, b: base.h[a:b] > p, b0, b1)
        bi = first_true(lambda a, b: brk.c[a:b] > p, k0, k1)
    else:
        pi = first_true(lambda a, b: base.l[a:b] < p, b0, b1)
        bi = first_true(lambda a, b: brk.c[a:b] < p, k0, k1)
    if pi >= 0:
        lv.pierced_at = int(base.ct[pi])
    if bi >= 0:
        lv.broken_at = int(brk.ct[bi])


def equal_levels(d: TFData, base: TFData, brk: TFData, k: int, cfg: dict) -> list[Level]:
    """EQH/EQL: due frattali dello stesso TF a distanza <= eq_tol_atr * ATR, senza superamenti in mezzo."""
    is_h, is_l = raw_fractals(d.h, d.l, k)
    tol_k, min_sep, max_lb = cfg["eq_tol_atr"], int(cfg["eq_min_separation"]), int(cfg["eq_max_lookback"])
    out: list[Level] = []
    for side, mask, arr in (("HIGH", is_h, d.h), ("LOW", is_l, d.l)):
        idxs = np.flatnonzero(mask)
        recent: list[Level] = []
        for pos in range(idxs.size):
            j = int(idxs[pos])
            a = d.atr[j]
            if np.isnan(a):
                continue
            tol = tol_k * a
            for i in idxs[:pos][::-1]:
                i = int(i)
                if j - i > max_lb:
                    break
                if j - i < min_sep or abs(arr[i] - arr[j]) > tol:
                    continue
                mid = arr[i + 1:j]
                if side == "HIGH":
                    price = float(max(arr[i], arr[j]))
                    if mid.size and mid.max() > price + tol:
                        continue
                else:
                    price = float(min(arr[i], arr[j]))
                    if mid.size and mid.min() < price - tol:
                        continue
                conf = int(d.ct[j + k])
                if any(abs(lv.price - price) <= tol and lv.broken_at > conf for lv in recent[-5:]):
                    break   # stesso livello già mappato e ancora valido
                typ = "EQH" if side == "HIGH" else "EQL"
                lv = Level(f"liq_{typ}_{d.tf}_{epoch_s(d.ts[j])}", typ, d.tf, side, price, int(d.ts[i]), conf)
                _set_times(lv, base, brk)
                recent.append(lv)
                out.append(lv)
                break
    return out


def previous_day_levels(daily: TFData, base: TFData, brk: TFData) -> list[Level]:
    """PDH/PDL: validi per la giornata successiva (dopo il venerdì, fino al lunedì)."""
    out: list[Level] = []
    if not len(daily):
        return out
    wd = wall_weekday(daily.ct + ny_offset_ns(daily.ct))
    for i in range(len(daily)):
        conf = int(daily.ct[i])
        exp = conf + (3 * DAY if wd[i] == 4 else DAY)
        for typ, side, price in (("PDH", "HIGH", daily.h[i]), ("PDL", "LOW", daily.l[i])):
            lv = Level(f"liq_{typ}_{epoch_s(daily.ts[i])}", typ, "1D", side, float(price), int(daily.ts[i]), conf, exp)
            _set_times(lv, base, brk)
            out.append(lv)
    return out


def session_levels(base: TFData, brk: TFData, sessions: dict, ttl_hours: float) -> list[Level]:
    """Massimo e minimo di ogni sessione, validi dalla fine della sessione per `ttl_hours`."""
    out: list[Level] = []
    if not len(base):
        return out
    off = ny_offset_ns(base.ts)
    wall = base.ts + off
    hh = wall_hour(wall)
    day0 = (wall // DAY) * DAY
    for name in ("ASIA", "LONDON", "NEW_YORK"):
        s, e = sessions[name]
        inside = in_hours(hh, s, e)
        if not inside.any():
            continue
        # fine sessione in orario di New York, poi riportata in UTC con l'offset della candela
        end_wall = day0 + e * HOUR + np.where((s > e) & (hh >= s), DAY, 0)
        end_utc = (end_wall - off)[inside]
        g = pd.DataFrame({"end": end_utc, "h": base.h[inside], "l": base.l[inside], "ts": base.ts[inside]}) \
            .groupby("end", sort=True).agg(h=("h", "max"), l=("l", "min"), ts=("ts", "min"))
        for end, row in zip(g.index.to_numpy(), g.itertuples(index=False)):
            conf = int(end)
            exp = conf + int(ttl_hours * HOUR)
            for suffix, side, price in (("H", "HIGH", row.h), ("L", "LOW", row.l)):
                typ = f"{name}_{suffix}"
                lv = Level(f"liq_{typ}_{epoch_s(conf)}", typ, "SESSION", side, float(price), int(row.ts), conf, exp)
                _set_times(lv, base, brk)
                out.append(lv)
    return out


class LevelTable:
    """Vista a colonne dei livelli, per filtrare in modo vettoriale."""

    def __init__(self, levels: list[Level]):
        self.levels = sorted(levels, key=lambda lv: (lv.confirmed_at, lv.id))
        f = lambda attr, dt: np.array([getattr(lv, attr) for lv in self.levels], dtype=dt)
        self.price = f("price", "float64")
        self.side = np.array([1 if lv.side == "HIGH" else -1 for lv in self.levels], dtype="int8")
        self.conf = f("confirmed_at", "int64")
        self.exp = f("expires_at", "int64")
        self.pierced = f("pierced_at", "int64")
        self.broken = f("broken_at", "int64")

    def active(self, t: int) -> np.ndarray:
        return (self.conf <= t) & (self.exp > t) & (self.broken > t)
