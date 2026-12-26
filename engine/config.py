"""Caricamento della configurazione YAML.

I file di `config/` sono quelli del progetto. Le impostazioni di chi installa l'app (nomi dei simboli presso
il suo broker, spread, pagina per il telefono) stanno in `config/local.yaml`, che non fa parte del
repository: così un aggiornamento del progetto non le cancella e nessun dato suo finisce su GitHub.
Modello: `config/local.example.yaml`."""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"


def _read(name: str) -> dict:
    with open(CONFIG_DIR / name, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _merge(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


LOCAL = "local.yaml"
_SECTIONS = ("instruments", "feeds")      # chiavi di local.yaml che riguardano gli altri due file


def load_local() -> dict:
    """Impostazioni locali, se ci sono. SMC_NO_LOCAL_CONFIG=1 le ignora (i test devono dare lo stesso esito ovunque)."""
    if os.environ.get("SMC_NO_LOCAL_CONFIG") == "1" or not (CONFIG_DIR / LOCAL).is_file():
        return {}
    local = _read(LOCAL)
    if not isinstance(local, dict):
        raise ValueError(f"config/{LOCAL}: il file deve contenere coppie chiave: valore")
    return local


def load_config(overrides: dict | None = None) -> dict:
    local = {k: v for k, v in load_local().items() if k not in _SECTIONS}
    cfg = _merge(_read("default.yaml"), local)
    return _merge(cfg, overrides) if overrides else cfg


def load_instruments() -> dict:
    return _merge(_read("instruments.yaml"), load_local().get("instruments") or {})


def load_feeds() -> dict:
    return _merge(_read("feeds.yaml"), load_local().get("feeds") or {})


def swing_k(cfg: dict, tf: str) -> int:
    k = cfg["swings"]["k"]
    return int(k.get(tf, k["default"]))
