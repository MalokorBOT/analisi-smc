"""Strategia A: trend + OB con confluenza FVG in Premium/Discount + conferma LTF.

Long (short speculare):
  1. trend 4H rialzista, trend 1D non ribassista
  2. OB rialzista (1H/4H) con confluenza FVG, con il centro in DISCOUNT del dealing range 4H
  3. primo ritorno del prezzo nell'OB (innesco)
  4. conferma: CHoCH/MSS rialzista su 5m o 15m entro `confirm_window` candele dal tocco
  5. ingresso alla chiusura della candela di conferma; stop sotto l'OB (o sotto il minimo
     fatto dopo il tocco, se più basso) meno il buffer; target sulla liquidità opposta
     più vicina che dà almeno min_rr, altrimenti NO_TRADE
"""
from __future__ import annotations

from ..context import Context
from ..dealing_range import range_at, zone_of
from ..tfdata import NEVER
from .base import Setup, atr_asof, confirm_deadline, entry_at, ltf_confirmation, pick_target, trend_asof

NAME = "A"


def generate(ctx: Context) -> list[Setup]:
    cfg = ctx.cfg["strategies"][NAME]
    dr = ctx.cfg["dealing_range"]
    d4, s4 = ctx.tfs[dr["tf"]], ctx.structure[dr["tf"]]
    base = ctx.base
    out: list[Setup] = []
    for tf in cfg["poi_tfs"]:
        for ob in ctx.obs.get(tf, ()):
            t0 = ob.touched_at
            if t0 == NEVER or (cfg["require_confluence"] and ob.confluence_at > t0):
                continue
            sign = 1 if ob.direction == "BULL" else -1
            if trend_asof(ctx, dr["tf"], t0) != sign or trend_asof(ctx, "1D", t0) == -sign:
                continue
            rng = range_at(d4, s4, t0, dr)
            if not rng or not rng["valid"]:
                continue
            zone = zone_of(rng, (ob.top + ob.bottom) / 2, dr)
            if zone != ("DISCOUNT" if sign == 1 else "PREMIUM"):
                continue
            trend_ev = s4.last_event(t0)
            s = Setup(
                id=f"A_{ob.id}", strategy=NAME, direction="LONG" if sign == 1 else "SHORT",
                armed_at=t0, expires_at=confirm_deadline(cfg["ltf_tfs"], t0, cfg["confirm_window"]),
                poi_ids=[ob.id] + list(ob.fvg_ids),
                pre_rules=[("trend_4h_allineato", trend_ev.id if trend_ev else None),
                           ("trend_1d_non_contrario", None),
                           ("ob_con_fvg", ob.id),
                           (f"poi_in_{zone.lower()}", ob.id),
                           ("poi_toccato", ob.id)],
                confirm_rule="conferma_ltf_choch", meta={"poi_tf": tf, "pd_zone": zone})
            out.append(s)

            ev = ltf_confirmation(ctx, cfg["ltf_tfs"], ob.direction, t0, t0, cfg["confirm_window"])
            limit = ev.confirmed_at if ev else s.expires_at
            if ob.invalidated_at <= limit:
                s.cancel(ob.invalidated_at, "POI_INVALIDATO")
                continue
            if ev is None:
                continue
            tc = ev.confirmed_at
            if trend_asof(ctx, dr["tf"], tc) != sign:
                s.cancel(tc, "TREND_4H_CAMBIATO")
                continue
            ent = entry_at(ctx, tc)
            if ent is None:
                s.cancel(tc, "CANDELA_BASE_MANCANTE")
                continue
            j, entry = ent
            i0 = base.idx_asof(t0)
            buf = cfg["stop_buffer_atr"] * atr_asof(ctx, tf, tc)
            if sign == 1:
                stop = min(ob.bottom, float(base.l[i0:j + 1].min())) - buf
            else:
                stop = max(ob.top, float(base.h[i0:j + 1].max())) + buf
            risk = (entry - stop) * sign
            s.confirmed_at, s.confirm_ref, s.entry_idx, s.entry, s.stop = tc, ev.id, j, entry, float(stop)
            if not risk > 0:
                s.reject_reason = "STOP_NON_VALIDO"
                continue
            if cfg.get("target_mode", "liquidity") == "fixed":     # variante: target a multiplo fisso del rischio
                rr = float(cfg.get("fixed_rr", cfg["min_rr"]))
                s.target, s.target_ref, s.rr, s.rr_ok = entry + sign * rr * risk, f"{rr:g}R", rr, True
                continue
            tgt = pick_target(ctx, s.direction, entry, risk, tc, cfg["min_rr"])
            if tgt is None:
                s.reject_reason = "RR_INSUFFICIENTE"
                continue
            s.target, s.target_ref, s.rr = tgt[0], tgt[1], round(tgt[2], 2)
            s.rr_ok = True
    return out
