"""JSON per le API locali e per i file pubblicati: stessa pulizia, stessi byte."""
from __future__ import annotations

import json
import math


def clean(x):
    """NaN e infinito non sono JSON valido: diventano null."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    return x


def dumps(obj) -> bytes:
    return json.dumps(clean(obj), ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")
