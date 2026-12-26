"""Catalogo degli strumenti letto dal terminale MetaTrader 5: cambi, indici e materie prime.

Ogni strumento porta lo stesso nome che ha nel terminale di chi usa l'app (i nomi cambiano da broker a broker),
quindi non c'è nessun nome da tradurre a mano. Per ciascuno si ricava dal terminale, con regole fisse:

- la classe (FX, INDEX_CFD, COMMODITY), dal gruppo in cui il broker lo ha messo e dalle sue valute;
- le valute di cui contano le news;
- il `point`, cioè la più piccola variazione di prezzo.

Azioni, ETF, criptovalute e tutto ciò che non rientra nelle tre classi restano fuori.
Qui si legge soltanto la scheda dei simboli: nessun dato del conto, nessun ordine.
"""
from __future__ import annotations

LABELS = {"FX": "Forex", "INDEX_CFD": "Indici", "COMMODITY": "Materie prime"}
ORDER = ("FX", "INDEX_CFD", "COMMODITY")
PRECIOUS = ("XAU", "XAG", "XPT", "XPD")
# valute che il calendario news chiama in un altro modo (stessa economia)
NEWS_ALIAS = {"CNH": "CNY", "RMB": "CNY", "RUR": "RUB"}
FIAT = frozenset("""USD EUR GBP JPY CHF AUD NZD CAD SEK NOK DKK PLN CZK HUF TRY ZAR MXN SGD HKD CNH CNY RMB
    ILS THB INR KRW BRL CLP COP ARS RUB RUR IDR NGN GEL RON BGN ISK AED SAR TWD PHP MYR KZT UAH EGP PEN VND
    QAR KWD BHD OMR JOD MAD PKR""".split())
CALC_FOREX = (0, 5)          # SYMBOL_CALC_MODE_FOREX e FOREX_NO_LEVERAGE


def _segments(info) -> list[str]:
    """Gruppi in cui il broker ha messo il simbolo, minuscoli, senza il nome del simbolo."""
    parts = [p for p in str(getattr(info, "path", "") or "").replace("/", "\\").split("\\") if p]
    return [p.lower() for p in parts[:-1]]


def _has(segments: list[str], words) -> bool:
    return any(w in seg for seg in segments for w in words)


def classify(info, groups: dict) -> str | None:
    """Classe dello strumento, oppure None se non è un cambio, un indice o una materia prima."""
    seg = _segments(info)
    base = str(getattr(info, "currency_base", "") or "").upper()
    profit = str(getattr(info, "currency_profit", "") or "").upper()
    if _has(seg, groups.get("exclude", ())):
        return None
    if base in PRECIOUS:
        return "COMMODITY"
    for cls in ("COMMODITY", "INDEX_CFD", "FX"):
        if _has(seg, groups.get(cls, ())):
            return cls
    if getattr(info, "trade_calc_mode", None) in CALC_FOREX and base in FIAT and profit in FIAT and base != profit:
        return "FX"                                    # broker senza gruppi parlanti: due valute vere = un cambio
    return None


def news_currencies(info, cls: str) -> list[str]:
    """Valute le cui news riguardano lo strumento. Cambi: tutte e due. Indici: quella in cui è quotato.
    Materie prime: quella di quotazione più il dollaro, in cui si formano i prezzi mondiali."""
    norm = lambda c: NEWS_ALIAS.get(c, c)
    base = str(getattr(info, "currency_base", "") or "").upper()
    profit = str(getattr(info, "currency_profit", "") or "").upper()
    if cls == "FX":
        raw = [base, profit]
    elif cls == "COMMODITY":
        raw = [profit, "USD"]
    else:
        raw = [profit]
    out = []
    for c in raw:
        c = norm(c)
        if c and c not in PRECIOUS and c not in out:
            out.append(c)
    return out


def describe(info, cls: str) -> dict:
    point = float(getattr(info, "point", 0.0) or 0.0)
    return {"type": cls, "currencies": news_currencies(info, cls), "point": point if point > 0 else None,
            "description": str(getattr(info, "description", "") or ""),
            "watched": bool(getattr(info, "visible", False))}          # presente nel Market Watch del terminale


def build_catalog(infos, groups: dict, project: dict | None = None, local: dict | None = None) -> dict:
    """Strumenti del terminale, per nome MT5.

    `project`: instruments.yaml del progetto. Di lì si prendono solo le conoscenze che il terminale non dà
    (pausa giornaliera, costo per i backtest), applicate al simbolo che porta quel nome MT5.
    `local`: sezione `instruments` di config/local.yaml: chi installa può correggere qualunque valore,
    e con `type` può far entrare un simbolo che le regole lasciano fuori."""
    project, local = project or {}, local or {}
    by_name = {str(v.get("mt5_symbol", k)): v for k, v in project.items()}
    local_by_name = {str(v.get("mt5_symbol", k)): v for k, v in local.items() if isinstance(v, dict)}
    out = {}
    for info in infos or ():
        name = str(info.name)
        mine = local_by_name.get(name, {})
        cls = mine.get("type") or classify(info, groups)
        if cls not in LABELS:
            continue
        inst = describe(info, cls)
        known = by_name.get(name, {})
        for key in ("quiet_hours_ny", "spread_backtest"):
            if key in known:
                inst[key] = known[key]
        inst.update({k: v for k, v in mine.items() if k != "mt5_symbol"})
        out[name] = inst
    return dict(sorted(out.items(), key=lambda kv: (ORDER.index(kv[1]["type"]), kv[0])))


def default_followed(catalog: dict, project: dict, limit: int) -> list[str]:
    """Strumenti seguiti al primo avvio: quelli del progetto che il terminale ha; se non ne ha nessuno
    (broker con altri nomi), quelli che l'utente tiene nel Market Watch; altrimenti i primi cambi."""
    names = [str(v.get("mt5_symbol", k)) for k, v in project.items()]
    picked = [n for n in names if n in catalog]
    if not picked:
        picked = [n for n, v in catalog.items() if v.get("watched")]
    if not picked:
        picked = [n for n, v in catalog.items() if v["type"] == "FX"][:4]
    return picked[:max(1, int(limit))]
