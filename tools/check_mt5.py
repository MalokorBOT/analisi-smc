"""Controlla MetaTrader 5 su questo computer e mostra che cosa l'app ci trova.

  python tools/check_mt5.py            (oppure doppio clic su "Controlla MetaTrader.bat")

L'app prende dal terminale l'elenco di cambi, indici e materie prime, coi nomi che usa il tuo broker:
non c'è nessun nome da impostare a mano. Questo controllo:
- verifica che il terminale risponda e sia collegato al server;
- elenca gli strumenti riconosciuti, divisi per classe, e i gruppi del terminale rimasti fuori;
- prova gli strumenti seguiti: candele disponibili e fuso del server sull'ultimo tick;
- se il fuso è sbagliato propone quello giusto e stampa le righe da mettere in config/local.yaml.

Legge soltanto: non invia ordini, non usa funzioni di trading e non legge i dati del conto.
"""
from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from connectors.base import localize  # noqa: E402
from connectors.live.mt5_catalog import LABELS, build_catalog, classify, default_followed  # noqa: E402
from engine.config import load_config, load_feeds, load_instruments, load_local  # noqa: E402

import pandas as pd  # noqa: E402

FRESH_TICK_S = 600
TZ_CANDIDATES = ["NY+7", "UTC", "Europe/Athens", "Europe/London", "Europe/Berlin", "Etc/GMT-2", "Etc/GMT-3"]
BARS = 2000                  # basta a dire se lo storico a 5 minuti c'è


def tz_lag(server_seconds: int, source_tz: str, now_s: float) -> float:
    """Secondi tra adesso e l'ultimo tick, letto con il fuso dato. Negativo = tick nel futuro = fuso sbagliato."""
    tick = localize(pd.to_datetime(pd.Series([int(server_seconds)]), unit="s"), source_tz)[0]
    return now_s - tick.timestamp()


def suggest_tz(server_seconds: int, now_s: float) -> str | None:
    """Con un tick fresco: il primo fuso con cui l'ultimo tick risulta di pochi secondi fa."""
    for tz in TZ_CANDIDATES:
        try:
            if -120 <= tz_lag(server_seconds, tz, now_s) <= FRESH_TICK_S:
                return tz
        except Exception:
            continue
    return None


def left_out(infos, groups: dict) -> list[tuple[str, int]]:
    """Gruppi del terminale i cui simboli non entrano nell'elenco, dal più numeroso."""
    count = Counter()
    for info in infos or ():
        if classify(info, groups) is None:
            parts = [p for p in str(getattr(info, "path", "") or "").replace("/", "\\").split("\\") if p]
            count["\\".join(parts[:-1]) or "(senza gruppo)"] += 1
    return count.most_common()


def check(mt5, catalog: dict, followed: list[str], source_tz: str, now_s: float | None = None,
          outside: list | None = None) -> dict:
    """Esegue i controlli e restituisce esito e impostazioni suggerite (niente stampa: così si può provare)."""
    now_s = time.time() if now_s is None else now_s
    info = mt5.terminal_info()
    out = {"connected": bool(getattr(info, "connected", False)), "company": getattr(info, "company", None),
           "classes": {key: [n for n, v in catalog.items() if v["type"] == key] for key in LABELS},
           "outside": outside or [], "symbols": {}, "local": {}, "problems": []}
    if not out["connected"]:
        out["problems"].append("Il terminale non è collegato al server: apri MetaTrader 5 e accedi a un conto (anche demo).")
    if not catalog:
        out["problems"].append("Nel terminale non risultano cambi, indici o materie prime: guarda i gruppi rimasti fuori "
                               "e aggiungi le loro parole in catalog.groups (config/local.yaml).")
    tz_seen = None
    for name in followed:
        row = {"found": name in catalog and bool(mt5.symbol_select(name, True))}
        if not row["found"]:
            out["problems"].append(f"{name}: non è tra gli strumenti del terminale. Toglilo dalla pagina (Strumenti…).")
            out["symbols"][name] = row
            continue
        rates = mt5.copy_rates_from_pos(name, mt5.TIMEFRAME_M5, 0, BARS)
        row["bars"] = 0 if rates is None else len(rates)
        if not row["bars"]:
            out["problems"].append(f"{name}: il terminale non dà candele a 5 minuti.")
        tick = mt5.symbol_info_tick(name)
        if tick is not None:
            lag = tz_lag(tick.time, source_tz, now_s)
            row["tick_lag_s"] = int(lag)
            if lag < -120:
                row["tz"] = "SBAGLIATO"
                tz_seen = tz_seen or suggest_tz(tick.time, now_s)
            else:
                row["tz"] = "OK" if lag <= FRESH_TICK_S else "NON_VERIFICABILE"
        out["symbols"][name] = row
    if any(r.get("tz") == "SBAGLIATO" for r in out["symbols"].values()):
        out["problems"].append(f"Il fuso del server non è {source_tz}." + (f" Sembra {tz_seen}." if tz_seen else
                               " Chiedi al broker il fuso del server."))
        if tz_seen:
            out["local"]["feeds"] = {"mt5_live": {"source_tz": tz_seen}}
    return out


def report(res: dict, source_tz: str) -> str:
    lines = [f"Terminale: {'collegato al server' if res['connected'] else 'NON collegato al server'}"
             + (f" ({res['company']})" if res.get("company") else ""), "",
             "Strumenti che l'app può analizzare, coi nomi del tuo terminale:"]
    for key, label in LABELS.items():
        names = res["classes"][key]
        lines.append(f"  {label} ({len(names)}): " + (", ".join(names) if names else "nessuno"))
    if res["outside"]:
        lines += ["", "Gruppi del terminale rimasti fuori (azioni, ETF e simili non sono previsti):"]
        lines += [f"  {group}: {n} simboli" for group, n in res["outside"][:12]]
        lines.append("  Se qui dentro c'è un gruppo di cambi, indici o materie prime, aggiungi una sua parola in "
                     "catalog.groups (config\\local.yaml).")
    lines += ["", "Strumenti seguiti adesso (si cambiano dalla pagina, pulsante \"Strumenti…\"):"]
    for name, r in res["symbols"].items():
        if not r["found"]:
            lines.append(f"  {name:12} NON TROVATO nel terminale")
            continue
        tz = {"OK": "fuso ok", "SBAGLIATO": "FUSO SBAGLIATO", "NON_VERIFICABILE": "fuso non verificabile (mercato chiuso)"}.get(r.get("tz"), "nessun tick")
        lines.append(f"  {name:12} ok | {r['bars']} candele lette | {tz}")
    lines.append("")
    if res["problems"]:
        lines += ["Da sistemare:"] + [f"  - {p}" for p in res["problems"]]
    else:
        lines.append(f"Tutto a posto: fuso del server {source_tz} compatibile. Spread normale e pause di ogni strumento "
                     "li misura l'app da sola sulle candele del terminale.")
    if res["local"]:
        import yaml
        lines += ["", "Righe da mettere in config\\local.yaml (crealo se non c'è, partendo da local.example.yaml):", "",
                  yaml.safe_dump(res["local"], allow_unicode=True, sort_keys=False).rstrip()]
    return "\n".join(lines)


def main() -> int:
    try:
        import MetaTrader5 as mt5  # noqa: N813
    except ImportError:
        print("Pacchetto MetaTrader5 non installato: esegui prima Installa.bat.")
        return 2
    if not mt5.initialize():
        print(f"MetaTrader 5 non raggiungibile: {mt5.last_error()}.\n"
              "Installa MetaTrader 5, aprilo, accedi a un conto (anche demo) e riprova.")
        return 2
    try:
        from server.service import load_followed
        cfg, project = load_config(), load_instruments()
        source_tz = load_feeds()["mt5_live"].get("source_tz", "NY+7")
        infos, groups = mt5.symbols_get(), cfg["catalog"]["groups"]
        catalog = build_catalog(infos, groups, project, load_local().get("instruments"))
        limit = int(cfg["live"].get("max_followed", 12))
        saved = [s for s in load_followed(ROOT / cfg["live"].get("followed_file", "data/seguiti.json"))][:limit]
        followed = saved or (default_followed(catalog, project, limit) if catalog else [])
        res = check(mt5, catalog, followed, source_tz, outside=left_out(infos, groups))
        print(report(res, source_tz))
        return 1 if res["problems"] else 0
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
