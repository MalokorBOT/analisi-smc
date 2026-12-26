"""Sintesi in italiano dello snapshot, scritta dal codice con frasi fisse.

Nessun modello linguistico: ogni frase è un modello di testo riempito con valori già presenti nello snapshot.
È anche l'unico materiale che viene passato all'LLM (llm/explain.py): quello che non è scritto qui, l'LLM non lo riceve.
"""
from __future__ import annotations

import pandas as pd

TEXT = {
    "VALIDO": "VALIDO", "IN_ATTESA": "IN ATTESA", "NO_TRADE": "NO TRADE",
    "BULL": "rialzista", "BEAR": "ribassista", "NON_DEFINITO": "non definito",
    "DISCOUNT": "discount", "PREMIUM": "premium", "EQUILIBRIUM": "equilibrio",
    "NEWS_DATI_ASSENTI": "calendario news non disponibile, quindi nessun via libera",
    "NEWS_BLOCCATO_NEWS": "news ad alto impatto nella finestra di blocco",
    "CONFERMA_LTF_ASSENTE": "manca la conferma sul timeframe basso",
    "NESSUN_SETUP": "nessun setup attivo",
    "DATI_DEGRADATI": "dati incompleti nelle ultime 24 ore",
    "FEED_FERMO": "feed fermo a mercato aperto",
    "FONTE_IN_ERRORE": "fonte dei dati in errore",
    "KILL_MERCATO_CHIUSO": "mercato chiuso o ora di rollover",
    "KILL_GAP_APERTURA": "gap di apertura troppo ampio",
    "KILL_SPREAD": "spread oltre il limite",
    "RR_INSUFFICIENTE": "rapporto rischio/rendimento sotto il minimo",
    "STOP_NON_VALIDO": "stop non valido", "STOP_TROPPO_AMPIO": "stop troppo ampio",
    "FEED_ASSENTE": "nessun calendario collegato", "FRESCHEZZA_SCONOSCIUTA": "età del calendario sconosciuta",
    "FEED_SCADUTO": "calendario scaduto", "VALUTA_NON_COPERTA": "valuta non coperta dal calendario",
    "FINESTRA_NON_COPERTA": "finestra temporale non coperta dal calendario",
    "VALUTE_STRUMENTO_NON_CONFIGURATE": "valute dello strumento non configurate",
    "news_ok": "news verificate", "kill_switch_off": "nessun blocco di mercato", "dati_ok": "dati completi",
    "rr_minimo": "rischio/rendimento minimo",
}


def tr(code) -> str:
    return TEXT.get(code, str(code).replace("_", " ").lower())


def level_name(lv: dict) -> str:
    name = lv["type"].replace("NEW_YORK", "NY")
    name = name[:-2] + " max" if name.endswith("_H") else name[:-2] + " min" if name.endswith("_L") else name
    return name if lv["tf"] in ("SESSION", "1D") else f"{name} {lv['tf']}"


def briefing(snap: dict, digits: int, tz: str = "Europe/Rome") -> list[dict]:
    """Lista ordinata di {key, title, text}. Prezzi con le cifre dello strumento, orari nel fuso `tz`."""
    num = lambda x, nd: f"{float(x):.{nd}f}".replace(".", ",")          # virgola decimale, come nel resto della pagina
    px = lambda x: "n.d." if x is None else num(x, digits)
    when = lambda iso: pd.Timestamp(iso).tz_convert(tz).strftime("%d/%m alle %H:%M")
    out = []
    add = lambda key, title, text: out.append({"key": key, "title": title, "text": text})
    price = snap["as_of"]["price"]

    # --- verdetto
    v = snap["verdict"]
    reasons = "; ".join(tr(r) for r in v["reasons"])
    add("verdetto", "Verdetto",
        f"{tr(v['state'])} per {snap['symbol']} alla candela chiusa il {when(snap['as_of']['close_time'])}, prezzo {px(price)}."
        + (f" Motivi: {reasons}." if reasons else ""))

    # --- top-down
    htf = snap["htf"]
    trends = [(tf, htf[tf]["trend"]) for tf in ("1D", "4H", "1H") if tf in htf]
    parts = [f"Trend {', '.join(f'{tf} {tr(t)}' for tf, t in trends)}."]
    kinds = {t for _, t in trends}
    if kinds == {"BULL"} or kinds == {"BEAR"}:
        parts.append(f"I timeframe alti sono allineati ({tr(kinds.pop())}).")
    else:
        parts.append("I timeframe alti non sono allineati.")
    for tf, h in htf.items():
        dr = h.get("dealing_range") if isinstance(h, dict) else None
        if "dealing_range" not in h:
            continue
        if dr is None:
            parts.append(f"Dealing range {tf} non definito.")
        else:
            parts.append(f"Dealing range {tf} tra {px(dr['low'])} e {px(dr['high'])}, equilibrio a {px(dr['eq'])}: "
                         f"il prezzo è al {num(dr['position_pct'], 1)}% del range, zona {tr(dr['zone'])}"
                         + ("." if dr["valid"] else " (range troppo stretto per essere affidabile)."))
    by_id = {e["id"]: e for e in snap["events"]}
    for tf in ("4H", "1H"):
        e = by_id.get(htf.get(tf, {}).get("last_event_id"))
        if e:
            parts.append(f"Ultimo evento di struttura {tf}: {e['type']} {tr(e['direction'])} a {px(e['price'])}, "
                         f"confermato il {when(e['confirmed_at'])}.")
    add("topdown", "Top-down", " ".join(parts))

    # --- livelli e zone
    lv = snap["levels"]
    parts = []
    intact = [x for x in lv["liquidity"] if x["status"] == "INTATTA"]
    above = min((x for x in intact if x["price"] > price), key=lambda x: x["price"], default=None)
    below = max((x for x in intact if x["price"] < price), key=lambda x: x["price"], default=None)
    parts.append("Liquidità intatta più vicina sopra il prezzo: "
                 + (f"{level_name(above)} a {px(above['price'])}." if above else "nessuna tra i livelli seguiti."))
    parts.append("Sotto il prezzo: " + (f"{level_name(below)} a {px(below['price'])}." if below else "nessuna tra i livelli seguiti."))
    zones = [("FVG", z) for z in lv["fvg"]] + [("order block", z) for z in lv["order_blocks"]]
    inside = [(k, z) for k, z in zones if z["bottom"] <= price <= z["top"]]
    for k, z in inside[:3]:
        parts.append(f"Il prezzo è dentro un {k} {z['tf']} {tr(z['direction'])} tra {px(z['bottom'])} e {px(z['top'])} "
                     f"({z['status'].lower()}).")
    if not inside:
        parts.append("Il prezzo non è dentro nessun FVG o order block seguito.")
    add("livelli", "Livelli", " ".join(parts))

    # --- setup
    if not snap["setups"]:
        add("setup", "Setup", "Nessun setup innescato.")
    else:
        parts = []
        for s in snap["setups"]:
            ok = [tr(c["rule"]) for c in s["checklist"] if c["ok"]]
            ko = [tr(c["rule"]) for c in s["checklist"] if not c["ok"]]
            t = f"Strategia {s['strategy']} {s['direction']}: {tr(s['state'])}."
            if ok:
                t += f" Regole soddisfatte: {', '.join(ok)}."
            if ko:
                t += f" Regole mancanti: {', '.join(ko)}."
            if s["entry"] is not None:
                t += f" Entrata {px(s['entry'])}, stop {px(s['stop'])}, target {px(s['target'])}"
                t += f", rischio/rendimento 1:{num(s['rr'], 2)}." if s["rr"] is not None else "."
            parts.append(t)
        parts.append("Le strategie sono sperimentali: sullo storico misurato non mostrano un vantaggio.")
        add("setup", "Setup", " ".join(parts))

    # --- news
    n = snap["news"]
    win = n["block_window_min"]
    if n["status"] == "DATI_ASSENTI":
        t = f"Calendario news non utilizzabile ({tr(n['reason'])}): senza calendario verificato il verdetto non può essere VALIDO."
    elif n["status"] == "BLOCCATO_NEWS":
        b = n["blocking_event"]
        t = (f"Blocco news: {b['currency']} {b['title']} il {when(b['time'])}; "
             f"la finestra di blocco va da {abs(win[0])} minuti prima a {win[1]} minuti dopo.")
    else:
        t = "News verificate: nessuna news ad alto impatto nella finestra di blocco."
    nxt = n.get("next_event")
    if nxt and n["status"] != "DATI_ASSENTI":
        t += f" Prossima news ad alto impatto: {nxt['currency']} {nxt['title']} il {when(nxt['time'])}."
    add("news", "News", t)

    # --- mercato e dati
    m, q = snap["market_state"], snap["data_quality"]
    parts = [f"Sessione {tr(m['session'])}{' in sovrapposizione' if m['overlap'] else ''}, mercato {'aperto' if m['market_open'] else 'chiuso'}."]
    if m["kill_reasons"]:
        parts.append(f"Blocchi di mercato attivi: {', '.join(tr(r) for r in m['kill_reasons'])}.")
    if m["spread_check"] == "NON_DISPONIBILE":
        parts.append("Spread non disponibile da questa fonte: il controllo sullo spread non è applicato.")
    parts.append("Dati completi." if q["status"] == "OK"
                 else f"Dati incompleti: {q['missing_bars_last_day']} candele mancanti nelle ultime 24 ore.")
    lv = snap.get("live") or {}
    if lv.get("source_error"):
        parts.append("La fonte dei dati non risponde: l'analisi è ferma all'ultima candela ricevuta.")
    elif lv.get("feed_stale"):
        parts.append("Il feed è fermo a mercato aperto.")
    elif lv and not lv.get("market_open_now", True):
        parts.append("Il mercato è chiuso in questo momento: l'analisi è ferma all'ultima candela.")
    add("mercato", "Mercato e dati", " ".join(parts))
    return out
