"""Pubblica l'analisi su una pagina GitHub statica, leggibile dal telefono fuori casa.

GitHub ospita solo file: non può interrogare questo servizio. Quindi è il servizio a inviare, a ogni
candela chiusa, gli stessi dati che dà alla pagina locale (stato, snapshot, grafici) come file JSON.

- ramo dati (`data_branch`): i file JSON, sempre un solo commit sovrascritto, così il repository non cresce;
- ramo pagina (`page_branch`): la pagina, inviata solo quando cambia (è quella che GitHub Pages pubblica).

Tutto ciò che viene inviato è pubblico. Non parte nessun dato personale: solo analisi e candele dei
simboli serviti; i messaggi d'errore vengono sostituiti da un testo generico. La pagina pubblicata
controlla da sola l'età dell'ultimo invio: se gli invii si fermano non mostra mai un via libera.

Un invio fallito non tocca l'analisi locale: l'errore si vede nello stato e si riprova.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from engine.config import ROOT
from .jsonutil import dumps

WEB = ROOT / "web"
PAGE_ASSETS = ["app.js", "style.css", "published.js", "icon-192.png", "icon-512.png", "icon-maskable-512.png",
               "apple-touch-icon.png", "favicon.ico"]
GENERIC_ERROR = "fonte dei dati in errore"


def _git(args: list[str], cwd: Path, timeout: float = 90.0) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}     # mai fermo ad aspettare una password
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace", env=env)
    if r.returncode != 0:
        verb = next((a for a in args if not a.startswith("-") and "=" not in a), args[0])       # salta le opzioni -c
        raise RuntimeError(f"git {verb}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def _auth_args(user: str | None, remote: str) -> list[str]:
    """Opzioni di git per inviare come un account GitHub preciso.

    Su questo PC possono esserci più accessi a GitHub (uno nell'ambiente normale, un altro dentro altre app):
    senza indicarlo, git usa quello attivo in quel momento, che può non avere i permessi sul repository.
    L'accesso si chiede a GitHub CLI (`gh auth token --user`), che lo legge dal portachiavi del sistema:
    il token passa solo da gh a git, non viene scritto né mostrato da nessuna parte."""
    gh = shutil.which("gh")
    if not user or not gh or not remote.startswith("https://github.com/"):
        return []
    if not re.fullmatch(r"[A-Za-z0-9-]+", user):
        raise ValueError(f"publish.github_user non valido: {user!r}")
    helper = (f"!f() {{ test \"$1\" = get || return 0; echo username={user}; "
              f"echo \"password=$('{gh}' auth token --hostname github.com --user {user})\"; }}; f")
    return ["-c", "credential.helper=", "-c", "credential.https://github.com.helper=",
            "-c", f"credential.https://github.com.helper={helper}"]


def file_key(symbol: str) -> str:
    """Nome di file per un simbolo. I broker usano anche punti, # e altri segni (EURUSD.r, #US30): lettere,
    cifre, _ e - restano, il resto diventa ~codice~. La pagina pubblicata fa lo stesso conto (web/published.js)."""
    if not symbol:
        raise ValueError("simbolo vuoto")
    return "".join(c if (c.isascii() and (c.isalnum() or c in "_-")) else f"~{ord(c):x}~" for c in symbol)


def page_url(cfg: dict) -> str:
    """Indirizzo della pagina: quello indicato, altrimenti quello che GitHub Pages dà al repository."""
    if cfg.get("page_url"):
        return cfg["page_url"]
    user, name = cfg["repo"].split("/", 1)
    return f"https://{user.lower()}.github.io/{name}/"


def check_config(cfg: dict) -> str | None:
    """None se la pubblicazione è configurata; altrimenti che cosa manca, in parole."""
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", cfg.get("repo") or ""):
        return ("pagina per il telefono non configurata: manca publish.repo (utente/repository) in config/local.yaml. "
                "Esegui \"Configura pagina telefono.bat\".")
    return None


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Publisher:
    def __init__(self, service, stats: dict, cfg: dict, root: Path = ROOT, git=_git, clock=time.time):
        self.service, self.stats, self.cfg = service, stats, cfg
        self.dir = Path(root) / cfg.get("dir", "publish_site")
        problem = check_config(cfg)
        if problem:
            raise ValueError(problem)
        self.repo = cfg["repo"]
        self.remote = cfg.get("remote") or f"https://github.com/{self.repo}.git"
        self.git, self.clock, self.root = git, clock, Path(root)
        self.auth = _auth_args(cfg.get("github_user"), self.remote)
        self.state = {"repo": self.repo, "page_url": page_url(cfg), "last_ok": None, "last_try": None,
                      "error": None, "pushes": 0, "push_ms": None}
        self._sig = self._pending = None
        self._last_push = self._last_try = 0.0
        self._ready: set[str] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ contenuto
    def build_files(self) -> dict[str, bytes]:
        """I file del ramo dati: le stesse risposte delle API locali, senza testi d'errore interni."""
        now = self.clock()
        st = self.service.status()
        symbols = {}
        for sym, info in st["symbols"].items():         # copie: lo stato del servizio non va modificato
            info = dict(info)
            if info.get("error"):
                info["error"] = GENERIC_ERROR
            if (info.get("live") or {}).get("source_error"):
                info["live"] = {**info["live"], "source_error": GENERIC_ERROR}
            symbols[sym] = info
        cal = dict(st.get("calendar") or {})
        cal["sources"] = [{**src, "error": "non disponibile" if src.get("error") else None} for src in cal.get("sources", [])]
        st = {**st, "symbols": symbols, "calendar": cal}
        heartbeat = int(self.cfg.get("heartbeat_s", 300))
        status = {**st, "catalog": False, "strategy_stats": self.stats, "llm": None, "published_at": _iso(now),
                  "heartbeat_s": heartbeat, "stale_after_s": int(self.cfg.get("stale_after_s", 900))}
        files = {"status.json": dumps(status)}
        limits = self.cfg.get("candles", {})
        for sym, info in st["symbols"].items():
            if not info["ready"]:
                continue
            snap = dict(self.service.snapshot(sym))
            if (snap.get("live") or {}).get("source_error"):
                snap["live"] = {**snap["live"], "source_error": GENERIC_ERROR}
            key = file_key(sym)
            files[f"snapshot/{key}.json"] = dumps(snap)
            for tf in st["timeframes"]:
                files[f"chart/{key}_{tf}.json"] = dumps(self.service.chart(sym, tf, int(limits.get(tf, 300))))
        return files

    def page_files(self) -> dict[str, bytes]:
        """I file del ramo pagina: la stessa pagina locale, con l'adattatore che legge i file pubblicati."""
        files = {name: (WEB / name).read_bytes() for name in PAGE_ASSETS}
        files["index.html"] = (WEB / "published.html").read_bytes()
        manifest = json.loads((WEB / "manifest.webmanifest").read_text(encoding="utf-8"))
        manifest.update(start_url="./", scope="./")
        for icon in manifest["icons"]:
            icon["src"] = icon["src"].replace("/static/", "")
        files["manifest.webmanifest"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        page_cfg = {"repo": self.repo, "branch": self.cfg.get("data_branch", "data"),
                    "poll_ms": int(self.cfg.get("page_poll_s", 120)) * 1000,
                    "stale_after_s": int(self.cfg.get("stale_after_s", 900))}
        files["config.js"] = ("window.SMC_PUBLISHED_CFG = " + json.dumps(page_cfg) + ";\n").encode("utf-8")
        files[".nojekyll"] = b""
        files["README.md"] = ("# Analisi SMC\n\nPagina generata e aggiornata in automatico. Analisi sperimentale su dati di "
                              "un conto demo: non è un servizio di segnali né una consulenza finanziaria.\n").encode("utf-8")
        return files

    # ------------------------------------------------------------------ git
    def _repo_dir(self, name: str) -> Path:
        d = self.dir / name
        if not (d / ".git").exists():
            d.mkdir(parents=True, exist_ok=True)
            self.git(["init", "-q"], d)
        if name not in self._ready:
            # I commit della pagina sono pubblici: portano il nome dell'account e l'indirizzo "noreply" di GitHub,
            # mai il nome e l'email che chi usa il PC ha messo nel proprio git.
            owner = self.cfg.get("github_user") or self.repo.split("/", 1)[0]
            for key, value in (("user.name", owner), ("user.email", f"{owner}@users.noreply.github.com"),
                               ("core.autocrlf", "false"), ("core.logAllRefUpdates", "false"), ("gc.auto", "0")):
                self.git(["config", key, value], d)
            self._ready.add(name)
        return d

    def _sync(self, d: Path, files: dict[str, bytes]) -> None:
        """Rende la cartella uguale a `files`: scrive ciò che è cambiato, toglie ciò che non c'è più."""
        keep = set()
        for rel, body in files.items():
            p = d / rel
            keep.add(p.resolve())
            if not p.exists() or p.read_bytes() != body:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(body)
        for p in sorted(d.rglob("*"), reverse=True):
            if ".git" in p.relative_to(d).parts:
                continue
            if p.is_file() and p.resolve() not in keep:
                p.unlink()
            elif p.is_dir() and not any(p.iterdir()):
                shutil.rmtree(p, ignore_errors=True)

    def _has_head(self, d: Path) -> bool:
        try:
            self.git(["rev-parse", "-q", "--verify", "HEAD"], d)
            return True
        except RuntimeError:
            return False

    def _commit_and_push(self, d: Path, branch: str, message: str) -> None:
        self.git(["add", "-A"], d)
        amend = ["--amend"] if self._has_head(d) else []                 # sempre un solo commit: il ramo non accumula storia
        self.git(["commit", "-q", "--allow-empty", *amend, "-m", message], d)
        self.git([*self.auth, "push", "-q", "-f", self.remote, f"HEAD:refs/heads/{branch}"], d)

    def publish_data(self, files: dict[str, bytes] | None = None) -> None:
        files = files if files is not None else self.build_files()
        d = self._repo_dir("data")
        self._sync(d, files)
        self._commit_and_push(d, self.cfg.get("data_branch", "data"), "Analisi aggiornata")
        self.state["pushes"] += 1
        if self.state["pushes"] % 40 == 0:                               # gli invii sovrascritti lasciano oggetti orfani in locale
            try:
                self.git(["gc", "-q", "--prune=now"], d, timeout=120)
            except Exception:
                pass

    def deploy_page(self) -> bool:
        """Invia la pagina solo se è cambiata rispetto all'ultimo invio. True se ha inviato."""
        d = self._repo_dir("page")
        self._sync(d, self.page_files())
        self.git(["add", "-A"], d)
        branch = self.cfg.get("page_branch", "main")
        if self._has_head(d) and not self.git(["status", "--porcelain"], d):
            # invariata in locale: si salta solo se su GitHub c'è davvero questa versione (un invio può essere fallito)
            online = self.git([*self.auth, "ls-remote", self.remote, f"refs/heads/{branch}"], d).split()
            if online and online[0] == self.git(["rev-parse", "HEAD"], d):
                return False
            self.git([*self.auth, "push", "-q", "-f", self.remote, f"HEAD:refs/heads/{branch}"], d)
            return True
        self._commit_and_push(d, branch, "Pagina aggiornata")
        return True

    # ------------------------------------------------------------------ ciclo
    def _signature(self) -> tuple:
        st = self.service.status()["symbols"]
        return tuple((s, v["version"], bool(v["error"])) for s, v in st.items() if v["ready"])

    def step(self) -> bool:
        """Un giro di controllo. Invia quando è arrivata una candela (o è cambiato lo stato della fonte) e,
        in ogni caso, a intervalli regolari: così la pagina distingue "niente di nuovo" da "invii fermi"."""
        now = self.clock()
        sig = self._signature()
        if not sig:
            return False
        if sig != self._sig:
            if sig != self._pending:                    # gli altri simboli stanno ancora aggiornando: si aspetta un giro
                self._pending = sig
                return False
        elif now - self._last_push < float(self.cfg.get("heartbeat_s", 300)):
            return False
        if self.state["error"] and now - self._last_try < float(self.cfg.get("retry_s", 60)):
            return False
        self._last_try = now
        self.state["last_try"] = _iso(now)
        try:
            files = self.build_files()
            if self._signature() != sig:                # un simbolo si è aggiornato a metà: si rifà al prossimo giro
                self._pending = None
                return False
            t0 = time.perf_counter()
            with self._lock:
                self.publish_data(files)
            self._sig, self._last_push = sig, now
            self.state.update(last_ok=_iso(now), error=None, push_ms=int((time.perf_counter() - t0) * 1000))
            return True
        except Exception as e:
            self.state["error"] = f"{type(e).__name__}: {e}"
            return False

    def start(self) -> None:
        def loop():
            try:
                self.deploy_page()
            except Exception as e:
                self.state["error"] = f"pagina non inviata: {type(e).__name__}: {e}"
            while not self._stop.is_set():
                self.step()
                self._stop.wait(float(self.cfg.get("check_s", 5)))
        self._thread = threading.Thread(target=loop, name="publisher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def status(self) -> dict:
        return dict(self.state)
