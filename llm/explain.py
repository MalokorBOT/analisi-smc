"""Spiegazione in linguaggio naturale dello snapshot, scritta da Claude e controllata dal codice.

Regola del progetto: nessun calcolo e nessun riconoscimento di pattern è affidato all'LLM.
- L'LLM riceve solo le frasi di `snapshot["briefing"]`, già scritte dal codice. Non riceve candele.
- Il verdetto lo mostra sempre il codice; il testo dell'LLM è un commento, mai una decisione.
- Il testo viene accettato solo se supera `check()`: ogni numero deve comparire nei fatti forniti,
  non può nominare un verdetto diverso da quelli presenti e non può dare indicazioni operative.
  Se non passa viene scartato e la pagina mostra soltanto la sintesi a frasi fisse.

Credenziali: le risolve il pacchetto `anthropic` (accesso `ant auth login` oppure ANTHROPIC_API_KEY).
Questo modulo non legge e non scrive chiavi.
"""
from __future__ import annotations

import hashlib
import importlib.util
import re
import threading

SYSTEM = """Sei la voce esplicativa di un'app di analisi dei mercati basata su Smart Money Concepts.
Un motore deterministico ha già calcolato tutto: trend, livelli, zone, setup, stato delle news e verdetto.
Ricevi i suoi risultati come elenco di fatti. Chi legge è un trader che conosce i termini (FVG, order block,
liquidità, dealing range) e vuole capire in poche righe perché il verdetto è quello e come si legano i fatti.

Il tuo testo viene controllato in automatico e scartato se non rispetta queste regole, che esistono perché
nell'app nessun numero e nessuna decisione devono nascere da un modello linguistico:

- Usa solo i fatti forniti. Se un'informazione non c'è, non supporla.
- Non fare calcoli: niente distanze, differenze, percentuali, medie, arrotondamenti o conteggi. Quando citi
  un numero copialo identico a come è scritto nei fatti; se non serve, non citarlo.
- Il verdetto lo ha deciso il motore: riportalo con le stesse parole e spiega i motivi indicati, senza
  correggerlo né attenuarlo.
- Non dare indicazioni operative e non fare previsioni: niente "compra", "vendi", "conviene entrare",
  niente probabilità o direzioni attese. Descrivi la situazione, non cosa fare.

Scrivi in italiano semplice, da 4 a 7 frasi, testo continuo senza titoli né elenchi. Parti dal verdetto e dal
suo motivo, poi il quadro dei timeframe alti, poi che cosa manca perché un setup diventi valido (se i fatti lo dicono)."""

FALLBACK_BETA = "server-side-fallback-2026-07-01"
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
VERDICT = re.compile(r"\bVALIDO\b|\bNO[ _]TRADE\b|\bIN[ _]ATTESA\b")
ADVICE = re.compile(r"\b(compra|comprare|acquista|vendi|vendere|ti consiglio|consiglio di|dovresti|conviene|"
                    r"entra (long|short)|apri (un )?(long|short))\b", re.IGNORECASE)
TF_DIGITS = {"1", "4", "5", "15", "30"}          # etichette dei timeframe (1D, 4H, 15m…): non sono calcoli


def facts_text(snap: dict) -> str:
    return "\n".join(f"{b['title']}: {b['text']}" for b in snap["briefing"])


def _numbers(text: str) -> set[str]:
    """Numeri del testo ridotti alle sole cifre, così 27532.69 e 27.532,69 sono lo stesso numero."""
    return {re.sub(r"[.,]", "", m) for m in NUMBER.findall(text)}


def check(text: str, snap: dict) -> list[str]:
    """Problemi trovati nel testo dell'LLM; lista vuota = accettato."""
    problems = []
    if not text.strip():
        return ["testo vuoto"]
    allowed = _numbers(facts_text(snap)) | TF_DIGITS
    extra = sorted(_numbers(text) - allowed)
    if extra:
        problems.append("numeri non presenti nei dati: " + ", ".join(extra[:6]))
    states = {snap["verdict"]["state"]} | {s["state"] for s in snap["setups"]}
    named = {m.replace(" ", "_") for m in VERDICT.findall(text)}
    if named - states:
        problems.append("nomina un verdetto diverso da quello del motore: " + ", ".join(sorted(named - states)))
    advice = ADVICE.search(text)
    if advice:
        problems.append(f"contiene un'indicazione operativa: «{advice.group(0)}»")
    if len(text) > 2500:
        problems.append("testo troppo lungo")
    return problems


class Explainer:
    """Una richiesta per stato dell'analisi: lo stesso stato non viene mai pagato due volte."""

    def __init__(self, cfg: dict, client=None):
        self.cfg = cfg
        self._client = client                      # iniettabile nei test
        self._cache: dict[str, dict] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def info(self) -> dict:
        installed = self._client is not None or importlib.util.find_spec("anthropic") is not None
        return {"enabled": bool(self.cfg.get("enabled", True)) and installed, "installed": installed,
                "model": self.cfg["model"]}

    def warm_up(self) -> None:
        """Carica il pacchetto in anticipo (può richiedere molti secondi): il primo clic non deve aspettarlo.
        Non crea il client e non manda nessuna richiesta."""
        if self._client is None and self.info()["enabled"]:
            try:
                import anthropic  # noqa: F401
            except Exception:
                pass

    def _get_client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(timeout=float(self.cfg.get("timeout_s", 90)))
        return self._client

    def explain(self, snap: dict) -> dict:
        base = {"symbol": snap["symbol"], "as_of": snap["as_of"]["close_time"], "model": self.cfg["model"],
                "text": None, "problems": [], "usage": None, "cached": False}
        info = self.info()
        if not info["enabled"]:
            return {**base, "status": "NON_DISPONIBILE",
                    "error": "pacchetto anthropic non installato" if not info["installed"] else "spiegazione disattivata in config"}
        facts = facts_text(snap)
        key = hashlib.sha256(f"{self.cfg['model']}\n{facts}".encode("utf-8")).hexdigest()
        with self._guard:
            lock = self._locks.setdefault(snap["symbol"], threading.Lock())
        with lock:                                     # due clic insieme: una sola richiesta
            if key in self._cache:
                return {**self._cache[key], "cached": True}
            out = {**base, **self._call(facts, snap)}
            if out["status"] in ("OK", "SCARTATA"):
                self._cache[key] = out
                if len(self._cache) > 200:
                    self._cache.pop(next(iter(self._cache)))
            return out

    def _call(self, facts: str, snap: dict) -> dict:
        try:
            import anthropic
            errors = anthropic
        except ImportError:                            # client finto nei test: nessuna classe d'errore del pacchetto
            errors = None
        try:
            r = self._get_client().beta.messages.create(
                model=self.cfg["model"], max_tokens=int(self.cfg.get("max_tokens", 16000)),
                betas=[FALLBACK_BETA], fallbacks="default",      # se il modello declina, risponde quello di riserva
                output_config={"effort": self.cfg.get("effort", "low")},
                system=SYSTEM,
                messages=[{"role": "user", "content": f"Fatti calcolati dal motore:\n\n{facts}"}],
            )
        except Exception as e:
            return {"status": "ERRORE", "error": _describe(e, errors)}
        usage = getattr(r, "usage", None)
        used = None if usage is None else {"input_tokens": getattr(usage, "input_tokens", None),
                                           "output_tokens": getattr(usage, "output_tokens", None)}
        model = getattr(r, "model", None) or self.cfg["model"]
        if r.stop_reason == "refusal":
            return {"status": "ERRORE", "error": "il modello ha declinato la richiesta", "usage": used, "model": model}
        if r.stop_reason == "max_tokens":
            return {"status": "ERRORE", "error": "risposta troncata (max_tokens)", "usage": used, "model": model}
        text = "".join(b.text for b in r.content if b.type == "text").strip()
        problems = check(text, snap)
        if problems:
            return {"status": "SCARTATA", "text": None, "problems": problems, "usage": used, "model": model}
        return {"status": "OK", "text": text, "usage": used, "model": model}


def _describe(e: Exception, errors) -> str:
    """Messaggio leggibile, dal caso più specifico al più generico."""
    no_login = "nessun accesso ad Anthropic su questo computer: accedi con `ant auth login` o imposta ANTHROPIC_API_KEY, poi riavvia il servizio"
    if "Could not resolve authentication method" in str(e):      # il pacchetto non trova né accesso né chiave: nessuna richiesta è partita
        return no_login
    if "credit balance is too low" in str(e):                    # accesso valido, ma l'organizzazione non ha crediti API
        return ("l'accesso ad Anthropic funziona ma l'organizzazione non ha crediti API: "
                "si acquistano nella Claude Console, alla voce Billing")
    if errors is not None:
        if isinstance(e, errors.AuthenticationError):
            return "credenziali Anthropic non valide o scadute: ripeti `ant auth login` o controlla ANTHROPIC_API_KEY"
        if isinstance(e, errors.PermissionDeniedError):
            return "le credenziali non hanno il permesso di usare questo modello"
        if isinstance(e, errors.NotFoundError):
            return "modello non trovato: controlla llm.model in config/default.yaml"
        if isinstance(e, errors.RateLimitError):
            return "troppe richieste: riprova tra poco"
        if isinstance(e, errors.APIStatusError):
            return f"errore dell'API ({e.status_code}): {e.message}"
        if isinstance(e, errors.APIConnectionError):
            return "connessione all'API non riuscita"
        if isinstance(e, errors.AnthropicError):
            return f"credenziali o configurazione Anthropic: {e}"
    return f"{type(e).__name__}: {e}"
