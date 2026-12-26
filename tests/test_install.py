"""Installazione su un altro computer: impostazioni locali, controllo di MetaTrader, pagina per il telefono."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import engine.config as config  # noqa: E402
from connectors.live.mt5_catalog import build_catalog, default_followed  # noqa: E402
from tools import check_mt5, setup_phone_page  # noqa: E402


def _with_local(local: dict | None, fn):
    """Esegue fn con una cartella config/ di prova che contiene (o no) un local.yaml."""
    old_dir, old_env = config.CONFIG_DIR, os.environ.pop("SMC_NO_LOCAL_CONFIG", None)
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("default.yaml", "instruments.yaml", "feeds.yaml"):
            shutil.copy(old_dir / name, Path(tmp) / name)
        if local is not None:
            (Path(tmp) / "local.yaml").write_text(yaml.safe_dump(local), encoding="utf-8")
        config.CONFIG_DIR = Path(tmp)
        try:
            return fn()
        finally:
            config.CONFIG_DIR = old_dir
            if old_env is not None:
                os.environ["SMC_NO_LOCAL_CONFIG"] = old_env


def test_local_settings_override_project_files_without_touching_them():
    base = (config.load_config(), config.load_instruments(), config.load_feeds())
    local = {"publish": {"enabled": True, "repo": "utente/pagina"},
             "instruments": {"NAS100": {"mt5_symbol": "NAS100.cash", "spread_typical": 2.5}},
             "feeds": {"mt5_live": {"source_tz": "UTC"}}}
    cfg, inst, feeds = _with_local(local, lambda: (config.load_config(), config.load_instruments(), config.load_feeds()))
    assert cfg["publish"]["enabled"] is True and cfg["publish"]["repo"] == "utente/pagina"
    assert cfg["publish"]["heartbeat_s"] == base[0]["publish"]["heartbeat_s"], "il resto resta quello del progetto"
    assert "instruments" not in cfg and "feeds" not in cfg
    assert inst["NAS100"]["mt5_symbol"] == "NAS100.cash" and inst["NAS100"]["spread_typical"] == 2.5
    assert inst["NAS100"]["point"] == base[1]["NAS100"]["point"] and inst["EURUSD"] == base[1]["EURUSD"]
    assert feeds["mt5_live"]["source_tz"] == "UTC" and feeds["mt5_live"]["connector"] == "mt5_terminal"
    # senza il file: esattamente i valori del progetto
    assert _with_local(None, lambda: (config.load_config(), config.load_instruments(), config.load_feeds())) == base
    # il file locale e l'ambiente creato dall'installazione non devono poter finire nel repository
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    assert "config/local.yaml" in ignored and ".venv/" in ignored


def test_example_local_file_is_valid_and_uses_known_keys():
    example = yaml.safe_load((ROOT / "config" / "local.example.yaml").read_text(encoding="utf-8"))
    assert set(example) <= {"instruments", "feeds", "publish", "live", "llm", "catalog"}
    assert all(set(v) <= {"type", "currencies", "spread_typical", "quiet_hours_ny"} for v in example["instruments"].values())
    assert set(example["live"]) <= set(config.load_config()["live"])
    assert "utente" in example["publish"]["repo"], "nel modello solo un nome di fantasia"


def _info(name, path, base, profit, point=0.00001, calc=0, visible=False, description=""):
    return types.SimpleNamespace(name=name, path=path, currency_base=base, currency_profit=profit, point=point,
                                 trade_calc_mode=calc, visible=visible, description=description)


OTHER_BROKER = [                                         # un broker con nomi e gruppi diversi da quelli del progetto
    _info("EURUSD.r", "Forex\\Majors\\EURUSD.r", "EUR", "USD", visible=True),
    _info("NAS100.cash", "CFD\\Indices\\NAS100.cash", "USD", "USD", point=0.01, calc=2),
    _info("XAUUSD.r", "Spot Metals\\XAUUSD.r", "XAU", "USD", point=0.01, calc=4),
    _info("AAPL", "Stocks\\US\\AAPL", "USD", "USD", point=0.01, calc=32),
]
NOW = 1_770_000_000.0                                   # un istante qualsiasi (febbraio 2026: New York a UTC-5, server a UTC+2)


def _fake_terminal(infos, tick_server_s, connected=True, bars=500):
    rates = np.zeros(bars, dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"),
                                  ("tick_volume", "i8"), ("spread", "i4")])
    names = [i.name for i in infos]
    return types.SimpleNamespace(
        TIMEFRAME_M5=5,
        terminal_info=lambda: types.SimpleNamespace(connected=connected, company="Broker di prova"),
        symbols_get=lambda: infos,
        symbol_select=lambda name, on: name in names,
        copy_rates_from_pos=lambda name, tf, pos, n: rates,
        symbol_info_tick=lambda name: types.SimpleNamespace(time=tick_server_s))


def _check(infos, tick_server_s, source_tz="NY+7", followed=None, **kw):
    groups = config.load_config()["catalog"]["groups"]
    catalog = build_catalog(infos, groups, config.load_instruments())
    followed = followed if followed is not None else default_followed(catalog, config.load_instruments(), 12)
    return check_mt5.check(_fake_terminal(infos, tick_server_s, **kw), catalog, followed, source_tz, now_s=NOW,
                           outside=check_mt5.left_out(infos, groups))


def test_mt5_check_lists_the_brokers_own_names_and_what_stays_out():
    res = _check(OTHER_BROKER, tick_server_s=int(NOW) + 2 * 3600 - 5)
    assert res["connected"] and res["problems"] == [], res["problems"]
    assert res["classes"] == {"FX": ["EURUSD.r"], "INDEX_CFD": ["NAS100.cash"], "COMMODITY": ["XAUUSD.r"]}
    assert res["outside"] == [("Stocks\\US", 1)]
    # nessun nome del progetto esiste da questo broker: si parte da ciò che l'utente tiene nel Market Watch
    assert list(res["symbols"]) == ["EURUSD.r"] and res["symbols"]["EURUSD.r"]["tz"] == "OK"
    text = check_mt5.report(res, "NY+7")
    assert "NAS100.cash" in text and "Stocks\\US: 1 simboli" in text and "Tutto a posto" in text
    # uno strumento seguito che il terminale non ha più: lo si dice, senza fermarsi
    res = _check(OTHER_BROKER, int(NOW) + 2 * 3600 - 5, followed=["EURUSD.r", "USTEC"])
    assert any("USTEC" in p for p in res["problems"]) and "NON TROVATO" in check_mt5.report(res, "NY+7")
    # terminale senza niente di riconoscibile: problema chiaro
    assert any("catalog.groups" in p for p in _check(OTHER_BROKER[3:], int(NOW))["problems"])


def test_mt5_check_detects_wrong_server_timezone_and_suggests_one():
    # server in UTC: letto come NY+7 l'ultimo tick finirebbe due ore nel futuro
    assert _check(OTHER_BROKER, tick_server_s=int(NOW) - 5, source_tz="UTC")["problems"] == []
    res = _check(OTHER_BROKER, tick_server_s=int(NOW) + 3 * 3600 - 5)
    assert res["symbols"]["EURUSD.r"]["tz"] == "SBAGLIATO" and res["local"]["feeds"] == {"mt5_live": {"source_tz": "Etc/GMT-3"}}, res
    assert "source_tz: Etc/GMT-3" in check_mt5.report(res, "NY+7")
    # mercato chiuso (tick vecchio): il fuso non si può verificare, e non si inventa un problema
    res = _check(OTHER_BROKER, tick_server_s=int(NOW) - 86400)
    assert res["symbols"]["EURUSD.r"]["tz"] == "NON_VERIFICABILE" and res["problems"] == [] and res["local"] == {}
    # terminale non collegato: è un problema anche se i simboli ci sono
    assert any("non è collegato" in p for p in _check(OTHER_BROKER, int(NOW), connected=False)["problems"])


def _setup(answers, runs, which=lambda t: "x", deploy=None, local_path=None):
    said, calls = [], []

    def run(args):
        calls.append(args)
        for prefix, result in runs:
            if args[:len(prefix)] == prefix:
                return result
        return 0, ""
    answers = iter(answers)
    code = setup_phone_page.setup(run=run, ask=lambda q: next(answers), say=said.append, which=which,
                                  local_path=local_path, deploy=deploy or (lambda cfg: None))
    return code, "\n".join(said), calls


def test_phone_page_setup_uses_the_account_at_the_keyboard_and_asks_before_publishing():
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / "local.yaml"
        local.write_text("instruments:\n  NAS100:\n    mt5_symbol: NAS100.cash\n", encoding="utf-8")
        before = local.read_text(encoding="utf-8")
        logged = [(["gh", "api", "user"], (0, "mario-rossi")), (["gh", "repo", "view"], (1, "not found"))]
        # manca gh / nessun accesso: si ferma spiegando che cosa fare, senza scrivere nulla
        code, text, calls = _setup([], [], which=lambda t: None if t == "gh" else "x", local_path=local)
        assert code == 2 and "cli.github.com" in text and calls == []
        code, text, calls = _setup([], [(["gh", "api", "user"], (1, "not logged in"))], local_path=local)
        assert code == 2 and "gh auth login" in text and local.read_text(encoding="utf-8") == before
        # risposta diversa da SI: nessun repository creato, nessun file toccato
        code, text, calls = _setup(["", "no"], logged, local_path=local)
        assert code == 1 and "PUBBLICO mario-rossi/analisi-smc-live" in text and "https://mario-rossi.github.io/analisi-smc-live/" in text
        assert not any(c[:3] == ["gh", "repo", "create"] for c in calls) and local.read_text(encoding="utf-8") == before
        # SI: crea il repository pubblico, salva le impostazioni (lasciando le altre), invia la pagina, attiva Pages
        deployed = []
        code, text, calls = _setup(["la-mia-pagina", "si"], logged, local_path=local, deploy=deployed.append)
        assert code == 0, text
        assert ["gh", "repo", "create", "mario-rossi/la-mia-pagina", "--public"] == [c for c in calls if c[:3] == ["gh", "repo", "create"]][0][:5]
        saved = yaml.safe_load(local.read_text(encoding="utf-8"))
        assert saved["publish"] == {"enabled": True, "repo": "mario-rossi/la-mia-pagina", "github_user": "mario-rossi"}
        assert saved["instruments"] == {"NAS100": {"mt5_symbol": "NAS100.cash"}}, "le altre impostazioni restano"
        assert deployed and deployed[0]["repo"] == "mario-rossi/la-mia-pagina" and deployed[0]["enabled"] is True
        assert any(c[:4] == ["gh", "api", "-X", "POST"] and c[4] == "repos/mario-rossi/la-mia-pagina/pages" for c in calls)
        assert not any("token" in " ".join(c) for c in calls), "nessun token chiesto o maneggiato"
        # invio fallito: lo dice, e le impostazioni restano per riprovare
        def broken(cfg):
            raise RuntimeError("rete assente")
        code, text, _ = _setup(["", "SI"], logged, local_path=local, deploy=broken)
        assert code == 2 and "rete assente" in text


def test_start_files_are_windows_batch_files_and_use_the_project_environment():
    names = ["Installa.bat", "Avvia app.bat", "Controlla MetaTrader.bat", "Configura pagina telefono.bat"]
    for name in names:
        raw = (ROOT / name).read_bytes()
        raw.decode("ascii")                                             # cmd legge male gli accenti
        assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""), f"{name}: servono ritorni a capo di Windows"
        assert b'cd /d "%~dp0"' in raw, f"{name}: deve funzionare da qualsiasi cartella"
    for name in names[1:]:
        assert b'.venv\\Scripts\\python.exe' in (ROOT / name).read_bytes(), f"{name}: usa l'ambiente creato da Installa.bat"
    install = (ROOT / "Installa.bat").read_text(encoding="ascii")
    assert "-m venv" in install and "requirements.txt" in install and "tests\\run_tests.py" in install
    reqs = [l for l in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]
    assert all("==" in l for l in reqs), "versioni fissate: l'altro PC installa quelle provate"
    assert not any("anthropic" in l for l in reqs), "la spiegazione di Claude è facoltativa: non si installa da sola"
