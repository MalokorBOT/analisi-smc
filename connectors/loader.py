"""Da file CSV a candele normalizzate + metadati della fonte."""
from __future__ import annotations

import pandas as pd

from engine.config import load_config, load_feeds, load_instruments
from normalizers.ohlc import normalize
from .ohlc import make_connector


def load_candles(path: str, feed_name: str, symbol: str, cfg: dict | None = None,
                 start_utc=None, end_utc=None) -> tuple[pd.DataFrame, dict, dict, dict]:
    """Restituisce (candele base, metadati feed, strumento, report di qualità)."""
    cfg = cfg or load_config()
    feeds, instruments = load_feeds(), load_instruments()
    if feed_name not in feeds:
        raise KeyError(f"Feed '{feed_name}' non definito in config/feeds.yaml. Disponibili: {list(feeds)}")
    instrument = instruments.get(symbol, {})
    conn = make_connector(feeds[feed_name]["connector"], path, feeds[feed_name], instrument)
    raw = conn.fetch(symbol, start_utc, end_utc)
    df, report = normalize(raw, cfg["base_tf"], cfg["quality"]["drop_flat_zero_volume"])
    meta = conn.meta()
    meta.update({"provider_symbol": symbol, "base_tf": cfg["base_tf"],
                 "resampled_tfs": [tf for tf in cfg["timeframes"] if tf != cfg["base_tf"]],
                 "day_boundary": "17:00 America/New_York"})
    return df, meta, instrument, report
