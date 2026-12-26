"""Orario di New York, sessioni e stato del mercato. Tutto in int64 ns."""
from __future__ import annotations

import numpy as np
import pandas as pd

NY = "America/New_York"
HOUR = 3_600_000_000_000
DAY = 24 * HOUR


def ny_offset_ns(ts_ns) -> np.ndarray:
    """Differenza (ora di New York - UTC) per ogni istante, in ns."""
    arr = np.atleast_1d(np.asarray(ts_ns, dtype="int64"))
    idx = pd.to_datetime(arr, unit="ns", utc=True)
    wall = idx.tz_convert(NY).tz_localize(None).as_unit("ns").asi8
    return wall - arr


def ny_wall_ns(ts_ns) -> np.ndarray:
    arr = np.atleast_1d(np.asarray(ts_ns, dtype="int64"))
    return arr + ny_offset_ns(arr)


def wall_hour(wall: np.ndarray) -> np.ndarray:
    return (wall % DAY) / HOUR


def wall_weekday(wall: np.ndarray) -> np.ndarray:
    """0 = lunedì ... 6 = domenica."""
    return ((wall // DAY) + 3) % 7


def market_closed(wall: np.ndarray) -> np.ndarray:
    """Weekend (ven 17:00 -> dom 18:00 NY) e ora di rollover 17:00-18:00 NY."""
    wd, hh = wall_weekday(wall), wall_hour(wall)
    return (wd == 5) | ((wd == 4) & (hh >= 17)) | ((wd == 6) & (hh < 18)) | ((hh >= 17) & (hh < 18))


def in_hours(hh: np.ndarray, start: float, end: float) -> np.ndarray:
    return (hh >= start) & (hh < end) if start < end else (hh >= start) | (hh < end)


def session_name(t_ns: int, sessions: dict) -> tuple[str, bool]:
    """(sessione, overlap) per un istante UTC."""
    hh = float(wall_hour(ny_wall_ns(t_ns))[0])
    name = "FUORI_SESSIONE"
    for key in ("ASIA", "LONDON", "NEW_YORK"):
        s, e = sessions[key]
        if bool(in_hours(np.array([hh]), s, e)[0]):
            name = key
    s, e = sessions["overlap"]
    return name, bool(in_hours(np.array([hh]), s, e)[0])


def session_codes(ts_ns: np.ndarray, sessions: dict) -> np.ndarray:
    """Etichetta di sessione per ogni istante (array di stringhe)."""
    hh = wall_hour(ny_wall_ns(ts_ns))
    out = np.full(hh.size, "FUORI_SESSIONE", dtype=object)
    for key in ("ASIA", "LONDON", "NEW_YORK"):
        s, e = sessions[key]
        out[in_hours(hh, s, e)] = key
    return out
