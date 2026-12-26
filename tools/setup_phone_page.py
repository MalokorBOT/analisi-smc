"""Collega l'app a una pagina pubblica su GitHub, per leggere l'analisi dal telefono.

  python tools/setup_phone_page.py     (oppure doppio clic su "Configura pagina telefono.bat")

Usa l'account GitHub di chi è al computer, tramite GitHub CLI (`gh`):
1. controlla che git e gh ci siano e che gh sia collegato a un account;
2. chiede conferma (la pagina è PUBBLICA) e crea il repository `<utente>/<nome>`;
3. scrive le impostazioni in config/local.yaml, che non viene mai inviato su GitHub;
4. invia la pagina e attiva GitHub Pages.
I dati arrivano poi dal servizio, quando lo si avvia con "Avvia app.bat".

Non chiede né conserva password o token: l'accesso è quello già fatto con `gh auth login`.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.config import CONFIG_DIR, LOCAL, load_config  # noqa: E402
from server.publisher import Publisher, page_url  # noqa: E402

DEFAULT_NAME = "analisi-smc-live"
HEADER = ("# Impostazioni di questo computer: prevalgono sui file del progetto e non vengono mai inviate su GitHub.\n"
          "# Modello con le spiegazioni: config/local.example.yaml\n")


def run(args: list[str]) -> tuple[int, str]:
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    return r.returncode, (r.stdout or r.stderr).strip()


def save_local(path: Path, publish: dict) -> dict:
    """Aggiorna solo la sezione `publish` del file locale, lasciando il resto com'è."""
    local = {}
    if path.is_file():
        local = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    local["publish"] = {**(local.get("publish") or {}), **publish}
    path.write_text(HEADER + yaml.safe_dump(local, allow_unicode=True, sort_keys=False), encoding="utf-8", newline="\n")
    return local


def setup(run=run, ask=input, say=print, which=shutil.which, local_path: Path | None = None, deploy=None) -> int:
    local_path = local_path or CONFIG_DIR / LOCAL
    for tool, where in (("git", "https://git-scm.com/download/win"), ("gh", "https://cli.github.com")):
        if which(tool) is None:
            say(f"Manca {tool}. Installalo da {where}, riapri questa finestra e riprova.")
            return 2
    code, login = run(["gh", "api", "user", "--jq", ".login"])
    if code != 0 or not re.fullmatch(r"[A-Za-z0-9-]+", login):
        say("GitHub CLI non è collegato a un account. Apri un terminale, esegui:  gh auth login\n"
            "segui le istruzioni nel browser e poi riprova. (Serve un account GitHub: è gratuito.)")
        return 2
    say(f"Account GitHub: {login}")
    name = (ask(f"Nome del repository per la pagina [{DEFAULT_NAME}]: ") or "").strip() or DEFAULT_NAME
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        say("Nome non valido: usa lettere, numeri, trattini e punti.")
        return 2
    repo = f"{login}/{name}"
    cfg = {**load_config()["publish"], "enabled": True, "repo": repo, "github_user": login, "page_url": ""}
    url = page_url(cfg)
    say(f"\nSto per creare il repository PUBBLICO {repo}.\n"
        f"Chiunque conosca l'indirizzo {url} vedrà grafici e analisi dei quattro strumenti.\n"
        "Non vengono inviati dati personali né dati del conto.")
    if (ask("Scrivi SI per procedere: ") or "").strip().upper() not in ("SI", "SÌ"):
        say("Annullato: non è stato creato né inviato nulla.")
        return 1
    code, _ = run(["gh", "repo", "view", repo, "--json", "name"])
    if code != 0:
        code, out = run(["gh", "repo", "create", repo, "--public", "--description",
                         "Analisi SMC: pagina generata e aggiornata in automatico. Sperimentale, non è un servizio di segnali."])
        if code != 0:
            say(f"Non sono riuscito a creare il repository: {out}")
            return 2
    save_local(local_path, {"enabled": True, "repo": repo, "github_user": login})
    say(f"Impostazioni scritte in {local_path.name}.")
    try:
        (deploy or (lambda c: Publisher(None, {}, c).deploy_page()))(cfg)
    except Exception as e:
        say(f"La pagina non è stata inviata: {e}\nLe impostazioni sono salvate: riprova più tardi con questo stesso comando.")
        return 2
    run(["gh", "api", "-X", "PATCH", f"repos/{repo}", "-f", f"default_branch={cfg['page_branch']}"])
    code, out = run(["gh", "api", "-X", "POST", f"repos/{repo}/pages", "-f", f"source[branch]={cfg['page_branch']}",
                     "-f", "source[path]=/"])
    if code != 0 and "already" not in out.lower() and "409" not in out:
        say(f"Pagina inviata, ma GitHub Pages non si è attivato da solo ({out[:120]}).\n"
            f"Attivalo a mano: github.com/{repo} > Settings > Pages > Branch: {cfg['page_branch']}.")
    say(f"\nFatto. Avvia l'app con \"Avvia app.bat\": dopo un paio di minuti la pagina è su\n  {url}\n"
        "Dal telefono aprila e scegli \"Aggiungi a schermata Home\".\n"
        "Per smettere di pubblicare: publish.enabled: false in config\\local.yaml.")
    return 0


if __name__ == "__main__":
    raise SystemExit(setup())
