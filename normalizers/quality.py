"""Controlli di qualità sulle candele base: buchi inattesi dentro l'orario di mercato."""
from __future__ import annotations

import numpy as np

from .sessions import DAY, HOUR, in_hours, market_closed, ny_wall_ns, wall_hour


def quiet_intervals(quiet) -> list[tuple[float, float]]:
    """`quiet` può essere un intervallo [inizio, fine] o una lista di intervalli: sempre lista di coppie."""
    if not quiet:
        return []
    if isinstance(quiet[0], (list, tuple)):
        return [(float(a), float(b)) for a, b in quiet]
    return [(float(quiet[0]), float(quiet[1]))]


def in_quiet_hours(ts_ns, quiet) -> np.ndarray:
    """True dove l'istante cade in una pausa propria dello strumento (ore di New York)."""
    wall = ny_wall_ns(ts_ns)
    out = np.zeros(wall.size, dtype=bool)
    hh = wall_hour(wall)
    for a, b in quiet_intervals(quiet):
        out |= in_hours(hh, a, b)
    return out


def measure_quiet_hours(ts_ns: np.ndarray, step: int, days: int = 30, max_presence: float = 0.25,
                        min_minutes: int = 30, min_days: int = 10) -> list[list[float]]:
    """Pause abituali di uno strumento, misurate sulle sue candele: le fasce orarie (ora di New York) in cui,
    nelle ultime `days` giornate con dati, una candela c'è meno di `max_presence` volte.

    Serve agli strumenti che non scambiano tutto il giorno (indici, metalli): senza, le ore in cui sono sempre
    chiusi conterebbero come dati mancanti. Una pausa misurata non apre mai un via libera: lì candele ferme
    valgono "mercato chiuso". Con poca storia (meno di `min_days` giornate) non si misura nulla."""
    ts_ns = np.asarray(ts_ns, dtype="int64")
    if ts_ns.size == 0:
        return []
    wall = ny_wall_ns(ts_ns)
    day = wall // DAY
    recent = np.unique(day)[-int(days):]
    if recent.size < min_days:
        return []
    wall = wall[day >= recent[0]]
    slots = int(DAY // step)
    presence = np.bincount(((wall % DAY) // step).astype("int64"), minlength=slots) / recent.size
    quiet = presence < max_presence
    out, i, need = [], 0, max(1, int(min_minutes * 60 * 1_000_000_000 // step))
    while i < slots:
        if not quiet[i]:
            i += 1
            continue
        j = i
        while j < slots and quiet[j]:
            j += 1
        if j - i >= need:
            out.append([round(i * step / HOUR, 2), round(j * step / HOUR, 2)])
        i = j
    return out


def missing_cumulative(ts_ns: np.ndarray, step: int, quiet=None) -> np.ndarray:
    """cum[j] = candele mancanti (a mercato aperto) prima della candela j.

    `quiet`: pausa propria dello strumento, in cui l'assenza di candele è normale e non si conta."""
    n = ts_ns.size
    per = np.zeros(n, dtype="int64")
    if n < 2:
        return per
    diff = np.diff(ts_ns)
    for g in np.flatnonzero(diff > step):
        miss = np.arange(ts_ns[g] + step, ts_ns[g + 1], step, dtype="int64")
        if miss.size:
            per[g + 1] = int((~market_closed(ny_wall_ns(miss)) & ~in_quiet_hours(miss, quiet)).sum())
    return np.cumsum(per)


def missing_last_day(cum: np.ndarray, j: int, bars_per_day: int) -> int:
    if j < 0:
        return 0
    return int(cum[j] - cum[max(j - bars_per_day, 0)])
