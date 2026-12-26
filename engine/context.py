"""Contesto di analisi: tutti i timeframe e tutti gli oggetti rilevati su una serie di candele.

Ogni oggetto porta i tempi in cui diventa noto e in cui cambia stato, quindi lo stesso
contesto serve sia allo snapshot "al tempo T" sia al backtest, senza lookahead.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from normalizers.quality import missing_cumulative
from normalizers.resample import bin_starts, resample
from . import kill_switch
from .config import load_config, swing_k
from .doji import detect_dojis
from .fvg import detect_fvgs
from .liquidity import LevelTable, equal_levels, previous_day_levels, session_levels
from .order_blocks import detect_order_blocks
from .structure import Structure, detect_structure
from .swings import detect_swings
from .tfdata import TFData, tf_ns


@dataclass
class Context:
    symbol: str
    cfg: dict
    instrument: dict
    feed: dict
    tfs: dict
    base: TFData
    swings: dict = field(default_factory=dict)
    structure: dict = field(default_factory=dict)
    fvgs: dict = field(default_factory=dict)
    obs: dict = field(default_factory=dict)
    dojis: dict = field(default_factory=dict)
    levels: list = field(default_factory=list)
    level_table: LevelTable = None
    kill: kill_switch.KillState = None
    missing_cum: np.ndarray = None
    quality: dict = field(default_factory=dict)
    daily_extra_days: int = 0        # candele 1D native, più vecchie delle candele base, usate per la struttura 1D

    @property
    def daily_history_days(self) -> int:
        """Candele 1D su cui poggia la struttura 1D: quelle ricampionate più la storia nativa, se c'è."""
        return self.daily_extra_days + (len(self.tfs["1D"]) if "1D" in self.tfs else 0)


MAX_DAILY_GAP_DAYS = 7      # buco massimo tra storia giornaliera nativa e candele ricampionate


def _daily_frames(frames: dict, daily_history: pd.DataFrame | None) -> tuple[pd.DataFrame | None, int]:
    """Serie 1D estesa all'indietro con candele giornaliere native (stesso confine: 17:00 New York).

    Lo stato del trend dipende da dove comincia la serie: con pochi mesi di candele base il trend 1D
    cambia secondo la finestra caricata. Restituisce (serie estesa, numero di candele aggiunte in testa)
    oppure (None, 0) se la storia manca, non è allineata o non è contigua.
    """
    df1 = frames.get("1D")
    if daily_history is None or df1 is None or not len(df1) or len(daily_history) < 2:
        return None, 0
    cols = ["open", "high", "low", "close"]
    hist = daily_history[cols].astype("float64")
    hist = hist[~hist.index.duplicated()].sort_index().dropna()
    hts = hist.index.as_unit("ns").asi8
    first = int(df1.index.as_unit("ns").asi8[0])
    if not np.array_equal(bin_starts(hts, "1D"), hts):          # giornata del broker diversa dalla nostra: non si mescola
        return None, 0
    old = hist[hts <= first]              # compresa la prima candela, che nel ricampionamento è tagliata dall'inizio dello storico
    if len(old) < 2:
        return None, 0
    last_old = int(old.index.as_unit("ns").asi8[-1])
    if first - last_old > MAX_DAILY_GAP_DAYS * tf_ns("1D"):
        return None, 0
    k = int(last_old == first)
    ext = pd.concat([old, df1.iloc[k:][cols]])
    ext.index.name = "ts"
    return ext, len(old) - k


def build_context(base_df: pd.DataFrame, symbol: str, cfg: dict | None = None, instrument: dict | None = None,
                  feed: dict | None = None, quality: dict | None = None,
                  daily_history: pd.DataFrame | None = None) -> Context:
    """`daily_history`: candele giornaliere native più vecchie delle candele base (indice UTC, OHLC),
    usate solo per swing e struttura del 1D. Tutto il resto si calcola come sempre sulle candele base."""
    cfg = cfg or load_config()
    instrument = instrument or {}
    base_tf = cfg["base_tf"]
    frames = {tf: resample(base_df, tf, base_tf) for tf in cfg["timeframes"]}
    tfs = {tf: TFData.from_frame(frames[tf], tf, cfg["atr_period"]) for tf in cfg["timeframes"]}
    base = tfs[base_tf]
    ctx = Context(symbol, cfg, instrument, feed or {}, tfs, base, quality=quality or {})

    for tf, d in tfs.items():
        ctx.swings[tf] = detect_swings(d, swing_k(cfg, tf), cfg["swings"]["min_dist_atr"])
        ctx.fvgs[tf] = detect_fvgs(d, base, cfg["fvg"]["min_size_atr"])
        ctx.structure[tf] = detect_structure(d, ctx.swings[tf], cfg["structure"]["displacement_atr"], ctx.fvgs[tf])

    ext_df, shift = _daily_frames(frames, daily_history)
    if ext_df is not None:
        ext = TFData.from_frame(ext_df, "1D", cfg["atr_period"])
        sw = detect_swings(ext, swing_k(cfg, "1D"), cfg["swings"]["min_dist_atr"])
        # gli imbalance che qualificano una rottura (MSS) si cercano sulla stessa serie lunga: uno appena prima
        # della finestra, altrimenti, mancherebbe e l'evento risulterebbe CHoCH invece di MSS
        fv = detect_fvgs(ext, base, cfg["fvg"]["min_size_atr"])
        st = detect_structure(ext, sw, cfg["structure"]["displacement_atr"], fv)
        # si riportano gli indici sulla serie ricampionata: gli oggetti nati prima della finestra restano fuori
        ctx.swings["1D"] = [replace(s, idx=s.idx - shift, confirmed_idx=s.confirmed_idx - shift)
                            for s in sw if s.idx >= shift]
        events = [replace(e, idx=e.idx - shift, broken_idx=max(e.broken_idx - shift, 0),
                          origin_idx=max(e.origin_idx - shift, 0)) for e in st.events if e.idx >= shift]
        ctx.structure["1D"] = Structure("1D", events, st.trend[shift:], st.range_high[shift:], st.range_low[shift:])
        ctx.daily_extra_days = shift

    ob = cfg["order_block"]
    for tf in ob["tfs"]:
        ctx.obs[tf] = detect_order_blocks(tfs[tf], base, ctx.structure[tf].events, ctx.fvgs[tf],
                                          ob["min_impulse_atr"], ob["max_lookback"], ob["zone"],
                                          cfg["fvg"]["exclude_across_gap"])
    for tf in cfg["doji"]["tfs"]:
        ctx.dojis[tf] = detect_dojis(tfs[tf], cfg["doji"])

    liq = cfg["liquidity"]
    brk = tfs[liq["break_tf"]]
    for tf in liq["eq_tfs"]:
        ctx.levels += equal_levels(tfs[tf], base, brk, swing_k(cfg, tf), liq)
    ctx.levels += previous_day_levels(tfs["1D"], base, brk)
    ctx.levels += session_levels(base, brk, cfg["sessions"], liq["session_level_ttl_hours"])
    ctx.level_table = LevelTable(ctx.levels)

    ks = cfg["kill_switch"]
    ctx.kill = kill_switch.compute(base, tfs[ks["gap_atr_tf"]], ks, instrument.get("spread_typical"))
    ctx.missing_cum = missing_cumulative(base.ts, tf_ns(base_tf), instrument.get("quiet_hours_ny"))
    return ctx


def truncate(base_df: pd.DataFrame, t_ns: int, base_tf: str) -> pd.DataFrame:
    """Solo le candele base già chiuse al tempo t (usato dai test anti-lookahead)."""
    ct = base_df.index.as_unit("ns").asi8 + tf_ns(base_tf)
    return base_df[ct <= t_ns]


def structure_of(ctx: Context, tf: str) -> Structure:
    return ctx.structure[tf]
