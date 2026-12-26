"""Test del motore su candele costruite a mano, con risposta nota."""
from __future__ import annotations

from engine.doji import detect_dojis
from engine.fvg import detect_fvgs, fill_pct
from engine.order_blocks import detect_order_blocks
from engine.structure import detect_structure
from engine.swings import Swing, detect_swings
from engine.tfdata import NEVER
from tests.helpers import from_closes, make_tf

DOJI_CFG = {"body_ratio_max": 0.10, "min_range_atr": 0.5, "long_shadow_ratio": 0.65,
            "cluster_window": 5, "cluster_max": 3}


def _hl(highs):
    return make_tf([(h - 0.5, h, h - 1.0, h - 0.5) for h in highs])


def test_swings_fractal_and_confirmation():
    d = _hl([10, 11, 12, 11, 10, 9, 10, 11, 10, 9])
    sw = detect_swings(d, k=2, min_dist_atr=0.0)
    assert [(s.kind, s.idx) for s in sw] == [("H", 2), ("L", 5), ("H", 7)]
    assert [s.confirmed_idx for s in sw] == [4, 7, 9]
    assert sw[0].confirmed_at == d.ct[4]


def test_swings_equal_highs_first_wins():
    d = _hl([1, 2, 5, 5, 2, 1, 0])
    sw = [s for s in detect_swings(d, k=2, min_dist_atr=0.0) if s.kind == "H"]
    assert [s.idx for s in sw] == [2]


def test_swings_alternation_keeps_most_extreme():
    d = make_tf([(h, h, h - 0.5, h) for h in [1, 3, 5, 4, 4.5, 6, 4, 3, 2]])
    sw = [s for s in detect_swings(d, k=2, min_dist_atr=0.0) if s.kind == "H"]
    assert [s.idx for s in sw] == [2, 5]
    assert sw[0].superseded_at == d.ct[7] and sw[1].superseded_at == NEVER


def test_fvg_zone_and_states():
    d = make_tf([
        (100, 101, 99, 100), (100, 101, 99, 100.5), (100.5, 101, 100, 100.8),
        (100.8, 104, 100.8, 103.8),          # candela centrale
        (103.8, 105, 102.5, 104.5),          # low 102.5 > high 101 -> FVG [101, 102.5]
        (104.5, 105, 102.2, 104),            # entra nella zona: PARZIALE (20%)
        (104, 104.5, 101.6, 103),            # supera il 50%: MITIGATO
        (103, 103.2, 100.5, 100.8),          # chiude sotto 101: INVALIDATO
    ])
    fv = detect_fvgs(d, d, min_size_atr=0.25)
    assert len(fv) == 1
    f = fv[0]
    assert (f.direction, f.idx, f.bottom, f.top, f.ce) == ("BULL", 3, 101.0, 102.5, 101.75)
    assert not f.across_gap and f.confirmed_at == d.ct[4]
    assert [f.status(int(d.ct[i])) for i in (4, 5, 6, 7)] == ["APERTO", "PARZIALE", "MITIGATO", "INVALIDATO"]
    assert fill_pct(f, d, int(d.ct[5])) == 20.0


def test_structure_bos_then_choch():
    d = from_closes([10, 11, 12, 11, 10.5, 11.5, 12.8, 13, 12.5, 12, 11, 10, 9.5])
    swings = [Swing("sh", "1H", "H", 2, int(d.ts[2]), 12.5, 4, int(d.ct[4])),
              Swing("sl", "1H", "L", 4, int(d.ts[4]), 10.0, 6, int(d.ct[6]))]
    st = detect_structure(d, swings, displacement_atr=1.5)
    assert [(e.type, e.direction, e.idx, e.origin_idx) for e in st.events] == [
        ("BOS", "BULL", 6, 4), ("CHoCH", "BEAR", 12, 7)]
    assert st.events[0].price == 12.5 and st.events[0].origin_price == 10.0
    assert list(st.trend[[5, 6, 11, 12]]) == [0, 1, 1, -1]
    assert st.range_low[8] == 10.0 and st.range_high[8] == 13.5
    # la sola shadow oltre il livello non è una rottura: a idx 11 il minimo è 9.5 ma la chiusura è 10
    assert d.l[11] < 10.0 and st.trend[11] == 1


def test_order_block_with_fvg_confluence():
    d = make_tf([
        (100, 100.5, 99.5, 100), (100, 101, 99.8, 100.8),
        (100.8, 102, 100.5, 101.5),          # swing high 102
        (101.5, 101.6, 100.6, 100.8), (100.8, 101, 100, 100.2),
        (100.2, 100.4, 99.6, 99.8),          # ultima candela ribassista: OB [99.6, 100.4]
        (99.8, 101.2, 99.7, 101.1),
        (101.1, 103.5, 100.3, 103.4),        # chiude sopra 102: BOS
        (103.4, 104.5, 102.5, 104.2),        # FVG [101.2, 102.5]
        (104.2, 104.6, 103.5, 104),
        (104, 104.2, 100.3, 101.0),          # ritorno nell'OB
        (101, 101.5, 100.5, 101.2),
    ])
    sw = detect_swings(d, k=2, min_dist_atr=0.0)
    fv = detect_fvgs(d, d, min_size_atr=0.25)
    st = detect_structure(d, sw, 1.5, fv)
    assert [(e.type, e.direction, e.idx, e.origin_idx) for e in st.events] == [("BOS", "BULL", 7, 5)]
    obs = detect_order_blocks(d, d, st.events, fv, min_impulse_atr=1.5, max_lookback=3)
    assert len(obs) == 1
    ob = obs[0]
    assert (ob.direction, ob.idx, ob.bottom, ob.top) == ("BULL", 5, 99.6, 100.4)
    assert ob.confirmed_at == d.ct[7] and ob.confluence_at == d.ct[8] and len(ob.fvg_ids) == 1
    assert ob.touched_at == d.ct[10] and ob.invalidated_at == NEVER
    assert [ob.status(int(d.ct[i])) for i in (8, 10)] == ["FRESCO", "MITIGATO"]


def test_doji_kinds_and_cluster():
    normal = (100, 101, 99.9, 100.8)
    grave = (100, 101, 99.95, 100.05)
    dragon = (100, 100.05, 99, 99.95)
    legged = (100, 100.5, 99.5, 100.02)
    d = make_tf([normal] * 4 + [grave] + [normal] * 3 + [dragon] + [normal] * 3 + [legged])
    dj = detect_dojis(d, DOJI_CFG)
    assert [(x.idx, x.kind, x.cluster) for x in dj] == [
        (4, "GRAVESTONE", False), (8, "DRAGONFLY", False), (12, "LONG_LEGGED", False)]
    d2 = make_tf([normal] * 4 + [legged, legged, legged])
    assert [x.cluster for x in detect_dojis(d2, DOJI_CFG)] == [False, False, True]
