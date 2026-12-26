"""Test della pubblicazione su GitHub: file inviati, ritmo degli invii, git vero su un remoto locale,
e la pagina pubblicata che blocca il verdetto quando gli invii si fermano. Nessuna rete richiesta."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from engine.config import ROOT, load_config
from server.jsonutil import dumps
from server.publisher import GENERIC_ERROR, Publisher, _auth_args, check_config, page_url
from tests.test_live import _service

CFG = {**load_config()["publish"], "repo": "utente/pagina"}
STATS = {"A": {"label": "sperimentale"}}


class FakeService:
    """Solo lo stato: basta per provare quando il pubblicatore decide di inviare."""

    def __init__(self):
        self.version, self.error = 1, None

    def status(self) -> dict:
        return {"symbols": {"EURUSD": {"ready": True, "version": self.version, "error": self.error}},
                "timeframes": [], "calendar": {"sources": []}}


def test_published_files_are_the_api_payloads_without_internal_details():
    svc, src, ts, k = _service()
    svc.refresh("EURUSD")
    pub = Publisher(svc, STATS, CFG, clock=lambda: 1798452000.0)
    files = pub.build_files()
    status = json.loads(files["status.json"])
    assert status["published_at"] == "2026-12-28T10:00:00Z" and status["stale_after_s"] == CFG["stale_after_s"]
    assert status["strategy_stats"] == STATS and status["llm"] is None and "publish" not in status
    assert files["snapshot/EURUSD.json"] == dumps(svc.snapshot("EURUSD")), "stessi byte dell'API locale"
    tfs = svc.status()["timeframes"]
    assert sorted(files) == sorted(["status.json", "snapshot/EURUSD.json", *[f"chart/EURUSD_{tf}.json" for tf in tfs]])
    for tf in tfs:
        chart = json.loads(files[f"chart/EURUSD_{tf}.json"])
        assert 0 < len(chart["candles"]) <= CFG["candles"][tf] + 1          # più l'eventuale candela in formazione
        assert chart["candles"][-1] == svc.chart("EURUSD", tf, CFG["candles"][tf])["candles"][-1]

    # fonte in errore: il verdetto bloccato si pubblica, il testo interno dell'errore no
    src.fail = True
    svc.refresh("EURUSD")
    files = pub.build_files()
    assert all(b"fonte caduta" not in body and b"RuntimeError" not in body for body in files.values())
    assert json.loads(files["status.json"])["symbols"]["EURUSD"]["error"] == GENERIC_ERROR
    snap = json.loads(files["snapshot/EURUSD.json"])
    assert snap["live"]["source_error"] == GENERIC_ERROR
    assert snap["verdict"]["state"] == "NO_TRADE" and "FONTE_IN_ERRORE" in snap["verdict"]["reasons"]
    assert svc.snapshot("EURUSD")["live"]["source_error"] != GENERIC_ERROR, "lo snapshot locale non viene modificato"


def test_publisher_sends_on_new_candle_on_heartbeat_and_retries_after_failure():
    svc, now, sent = FakeService(), [1000.0], []
    pub = Publisher(svc, STATS, CFG, clock=lambda: now[0])
    pub.build_files = lambda: {"status.json": b"{}"}
    fail = [False]

    def fake_publish(files=None):
        if fail[0]:
            raise RuntimeError("rete assente")
        sent.append(now[0])
    pub.publish_data = fake_publish

    assert pub.step() is False, "primo giro: si aspetta che tutti i simboli abbiano finito di aggiornarsi"
    assert pub.step() is True and len(sent) == 1
    assert pub.step() is False, "niente di nuovo: nessun invio"
    now[0] += CFG["heartbeat_s"] - 1
    assert pub.step() is False
    now[0] += 2
    assert pub.step() is True and len(sent) == 2, "invio periodico anche senza novità"

    svc.version = 2                                    # candela nuova
    assert pub.step() is False and pub.step() is True and len(sent) == 3
    svc.error = "fonte caduta"                         # anche il cambio di stato della fonte va pubblicato subito
    assert pub.step() is False and pub.step() is True and len(sent) == 4
    svc.error = None
    assert pub.step() is False and pub.step() is True and len(sent) == 5

    svc.version, fail[0] = 3, True                     # invio fallito: resta l'errore, l'analisi locale non ne risente
    assert pub.step() is False and pub.step() is False
    assert "rete assente" in pub.status()["error"] and len(sent) == 5
    fail[0] = False
    assert pub.step() is False, "si riprova solo dopo l'attesa"
    now[0] += CFG["retry_s"] + 1
    assert pub.step() is True and pub.status()["error"] is None and len(sent) == 6
    assert pub.status()["last_ok"] is not None


def test_publishing_is_off_and_unconfigured_out_of_the_box():
    """Chi installa l'app non deve trovarsi collegato all'account di nessun altro."""
    factory = load_config()["publish"]
    assert factory["enabled"] is False and factory["repo"] == "" and factory["github_user"] == "" and factory["page_url"] == ""
    assert "non configurata" in check_config(factory)
    try:
        Publisher(FakeService(), STATS, factory)
        raise AssertionError("senza repository il pubblicatore non deve partire")
    except ValueError:
        pass
    assert check_config(CFG) is None and check_config({**CFG, "repo": "solo-nome"}) is not None
    assert page_url({"repo": "Mario-Rossi/analisi", "page_url": ""}) == "https://mario-rossi.github.io/analisi/"
    assert page_url({"repo": "a/b", "page_url": "https://esempio.test/x/"}) == "https://esempio.test/x/"


def _git(args, cwd):
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True,
                          encoding="utf-8").stdout.strip()


def test_publisher_pushes_one_overwritten_commit_to_a_real_remote():
    if shutil.which("git") is None:
        print("      git non installato: prova dell'invio saltata")
        return
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        remote = tmp / "remoto.git"
        _git(["init", "-q", "--bare", str(remote)], tmp)
        pub = Publisher(FakeService(), STATS, {**CFG, "remote": str(remote)}, root=tmp)

        pub.publish_data({"status.json": b'{"n":1}', "snapshot/EURUSD.json": b"{}", "snapshot/US30.json": b"{}"})
        pub.publish_data({"status.json": b'{"n":2}', "snapshot/EURUSD.json": b"{}"})       # US30 non più servito
        pub.publish_data({"status.json": b'{"n":3}', "snapshot/EURUSD.json": b"{}"})
        assert _git(["rev-list", "--count", "data"], remote) == "1", "il ramo dati non accumula storia"
        assert _git(["show", "data:status.json"], remote) == '{"n":3}'
        assert _git(["ls-tree", "-r", "--name-only", "data"], remote).split() == ["snapshot/EURUSD.json", "status.json"]

        assert pub.deploy_page() is True
        assert pub.deploy_page() is False, "pagina invariata: nessun invio"
        _git(["update-ref", "-d", "refs/heads/main"], remote)                  # come un primo invio fallito:
        assert pub.deploy_page() is True, "pagina invariata in locale ma assente online: va inviata"
        assert pub.deploy_page() is False
        names = _git(["ls-tree", "-r", "--name-only", "main"], remote).split()
        assert {"index.html", "app.js", "style.css", "published.js", "config.js", "manifest.webmanifest",
                ".nojekyll", "icon-192.png"} <= set(names)
        index = _git(["show", "main:index.html"], remote)
        assert "/static/" not in index and 'name="robots" content="noindex"' in index and "consulenza finanziaria" in index
        assert _git(["show", "main:app.js"], remote) == (ROOT / "web" / "app.js").read_text(encoding="utf-8").strip()
        manifest = json.loads(_git(["show", "main:manifest.webmanifest"], remote))
        assert manifest["start_url"] == "./" and all(not i["src"].startswith("/") for i in manifest["icons"])
        conf = _git(["show", "main:config.js"], remote)
        assert '"repo": "utente/pagina"' in conf and '"branch": "data"' in conf
        assert _git(["rev-list", "--count", "main"], remote) == "1"
        for branch in ("main", "data"):                # niente dati personali nei commit: mai nome ed email del git di chi usa il PC
            assert _git(["log", "-1", "--format=%an <%ae>", branch], remote) == "utente <utente@users.noreply.github.com>"


def test_push_names_the_github_account_and_never_carries_a_secret():
    args = _auth_args("utente-prova", "https://github.com/utente-prova/pagina.git")
    if shutil.which("gh") is None:
        assert args == []                              # senza GitHub CLI restano le credenziali normali di git
    else:
        assert args[:4] == ["-c", "credential.helper=", "-c", "credential.https://github.com.helper="], "gli altri accessi si escludono"
        assert "username=utente-prova" in args[5] and "auth token --hostname github.com --user utente-prova" in args[5]
        assert "gho_" not in args[5] and "ghp_" not in args[5], "nel comando c'è la richiesta del token, mai il token"
    assert _auth_args(None, "https://github.com/utente-prova/pagina.git") == []
    assert _auth_args("utente-prova", "C:/remoto.git") == [], "solo verso GitHub"
    try:
        _auth_args("x; rm -rf /", "https://github.com/a/b.git")
        raise AssertionError("un nome non valido deve essere rifiutato")
    except ValueError:
        pass


def test_published_page_blocks_when_publishing_stops():
    """L'adattatore della pagina (web/published.js) con rete e orologio finti, eseguito da node."""
    if shutil.which("node") is None:
        print("      node non installato: prova della pagina pubblicata saltata")
        return
    r = subprocess.run(["node", str(ROOT / "tests" / "published_check.js")], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)

    fresh = out["fresh"]
    assert fresh["published"]["stale"] is False and fresh["published"]["mode"] == "DIRETTA" and fresh["published"]["age_s"] == 30
    assert fresh["verdict"] == "VALIDO" and fresh["snapVerdict"]["state"] == "VALIDO" and fresh["untouched"]
    assert fresh["version"] == "2026-12-28T09:55:00Z|7"
    assert fresh["urls"] == ["https://api.github.com/repos/u/r/git/ref/heads/data",
                             "https://raw.githubusercontent.com/u/r/aaa/status.json",
                             "https://raw.githubusercontent.com/u/r/aaa/snapshot/EURUSD.json"]
    assert out["quiet"] == 0, "tra un controllo e l'altro non si interroga GitHub"

    stale = out["stale"]                               # la regola: mai un via libera con dati fermi
    assert stale["published"]["stale"] is True and stale["verdict"] == "NO_TRADE"
    assert stale["snapVerdict"] == {"state": "NO_TRADE", "reasons": ["PUBBLICAZIONE_FERMA"]}
    assert stale["setups"] == [["NO_TRADE", "PUBBLICAZIONE_FERMA"], ["IN_ATTESA", "PUBBLICAZIONE_FERMA"]]
    assert stale["flag"] and stale["originalIntact"]

    assert out["recovered"]["stale"] is False and out["recovered"]["verdict"] == "VALIDO"
    assert "https://raw.githubusercontent.com/u/r/bbb/snapshot/EURUSD.json" in out["recovered"]["urls"]
    assert out["cache"]["mode"] == "CACHE" and out["cache"]["urls"][1] == "https://raw.githubusercontent.com/u/r/data/status.json"
    assert out["noBackwards"] is True
    assert out["offline"] == {"stale": True, "verdict": "NO_TRADE"}
    assert "non raggiungibili" in out["unreachable"]
    pure = out["pure"]
    assert pure["clockBehind"] == {"age_s": 0, "stale": False} and pure["noDate"] == {"age_s": None, "stale": True}
    assert pure["edge"] == [False, True] and pure["chartFile"] == "chart/NAS100_15m.json" and pure["badSymbol"] == "rifiutato"
    assert pure["oddSymbol"] == "snapshot/~2e~~2e~~2f~x.json" and pure["badTf"] == "rifiutato"
