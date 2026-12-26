"""Servizio locale: API JSON + pagina del grafico. Solo libreria standard, in ascolto solo su questo computer.

  python -m server.app --source replay                      # CSV della cartella data riprodotti come live
  python -m server.app --source replay --speed 300 --start 2026-11-02T08:00:00Z
  python -m server.app --source mt5                         # terminale MetaTrader 5 aperto e collegato
  python -m server.app --source replay --calendar data/calendar/archive   # replay con il calendario archiviato

Poi apri http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from connectors.calendar import load_calendar
from connectors.live import make_live_source
from connectors.live.mt5_catalog import LABELS, default_followed
from engine.config import ROOT, load_config, load_feeds, load_instruments, load_local
from llm import Explainer
from .calendar_service import CalendarService
from .history import strategy_stats
from .jsonutil import dumps
from .power import keep_awake
from .publisher import Publisher, check_config, page_url
from .service import LiveService, load_followed

WEB = ROOT / "web"
mimetypes.add_type("application/manifest+json", ".webmanifest")


def make_handler(service: LiveService, stats: dict, port: int, explainer: Explainer | None = None,
                 publisher: Publisher | None = None):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}
    llm_info = lambda: explainer.info() if explainer is not None else {"enabled": False, "installed": False, "model": None}

    class Handler(BaseHTTPRequestHandler):
        server_version = "TradingAppSMC/0.2"

        def log_message(self, *a):  # niente log per ogni richiesta
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass                                     # la pagina è stata chiusa prima della risposta: niente da segnalare

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, dumps(obj), "application/json; charset=utf-8")

        def _static(self, rel: str) -> None:
            path = (WEB / rel).resolve()
            if WEB.resolve() not in path.parents or not path.is_file():
                return self._json({"error": "non trovato"}, 404)
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self._send(200, path.read_bytes(), ctype)

        def do_GET(self):  # noqa: N802
            if self.headers.get("Host", "") not in allowed_hosts:      # solo richieste fatte a questo computer
                return self._json({"error": "host non ammesso"}, 403)
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/":
                    return self._static("index.html")
                if u.path.startswith("/static/"):
                    return self._static(u.path[len("/static/"):])
                if u.path == "/api/status":
                    return self._json({**service.status(), "strategy_stats": stats, "llm": llm_info(),
                                       "publish": publisher.status() if publisher is not None else None})
                if u.path == "/api/snapshot":
                    return self._json(service.snapshot(q["symbol"]))
                if u.path == "/api/chart":
                    return self._json(service.chart(q["symbol"], q.get("tf", "15m"), int(q.get("limit", 1500))))
                if u.path == "/api/catalog":
                    return self._json({**service.catalog(), "labels": LABELS})
                return self._json({"error": "non trovato"}, 404)
            except LookupError as e:                 # KeyError: parametro o simbolo; LookupError: non pronto
                code = 404 if isinstance(e, KeyError) else 503
                return self._json({"error": str(e).strip("'\"")}, code)
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            except Exception as e:
                return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        def do_POST(self):  # noqa: N802
            """Azioni: la spiegazione LLM (l'unica che costa) e la scelta degli strumenti seguiti.
            Solo dalla pagina servita da questo servizio."""
            if self.headers.get("Host", "") not in allowed_hosts:
                return self._json({"error": "host non ammesso"}, 403)
            origin = self.headers.get("Origin")
            if self.headers.get("X-SMC") != "1" or (origin is not None and origin not in allowed_origins):
                return self._json({"error": "richiesta non ammessa"}, 403)       # un altro sito non può far spendere
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/api/explain":
                    if explainer is None:
                        return self._json({"error": "spiegazione non configurata"}, 503)
                    return self._json(explainer.explain(service.snapshot(q["symbol"])))
                if u.path == "/api/follow":
                    return self._json({"followed": service.follow(q["symbol"])})
                if u.path == "/api/unfollow":
                    return self._json({"followed": service.unfollow(q["symbol"])})
                return self._json({"error": "non trovato"}, 404)
            except LookupError as e:
                return self._json({"error": str(e).strip("'\"")}, 404 if isinstance(e, KeyError) else 503)
            except ValueError as e:                      # richiesta che non si può soddisfare: il testo dice perché
                return self._json({"error": str(e)}, 409)
            except Exception as e:
                return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    return Handler


ALREADY_RUNNING = 10        # codice d'uscita: non è un errore, il file di avvio lo riconosce e chiude la finestra


def already_running(host: str, port: int) -> bool | None:
    """True se su quella porta risponde già quest'app, False se risponde altro, None se la porta è libera."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))       # mai tramite un proxy
        with opener.open(f"http://{host}:{port}/api/status", timeout=3) as r:
            body = json.loads(r.read().decode("utf-8"))
        return isinstance(body, dict) and "symbols" in body and "base_tf" in body
    except urllib.error.HTTPError:
        return False
    except (OSError, ValueError):
        try:                                             # nessuna risposta HTTP: la porta è libera o è di un altro programma?
            import socket
            with socket.create_connection((host, port), timeout=1):
                return False
        except OSError:
            return None


def main(argv=None) -> int:
    cfg = load_config()
    instruments = load_instruments()
    ap = argparse.ArgumentParser(description="Servizio live + grafico")
    ap.add_argument("--source", choices=["replay", "mt5"], required=True)
    ap.add_argument("--symbols", nargs="+", default=None,
                    help="strumenti da seguire; con mt5, senza questa opzione: quelli scelti dalla pagina")
    ap.add_argument("--port", type=int, default=int(cfg["live"]["port"]))
    ap.add_argument("--data-dir", default="data", help="solo replay: cartella dei CSV")
    ap.add_argument("--start", default=None, help="solo replay: istante UTC di partenza (ISO)")
    ap.add_argument("--speed", type=float, default=60.0, help="solo replay: secondi simulati per secondo reale")
    ap.add_argument("--calendar", default=None,
                    help="solo replay: calendario storico (cartella dell'archivio Forex Factory o file CSV)")
    ap.add_argument("--no-calendar", action="store_true", help="solo mt5: non scaricare il calendario news")
    ap.add_argument("--open", action="store_true", help="apre la pagina nel browser appena il servizio è pronto")
    ap.add_argument("--no-publish", action="store_true", help="solo mt5: non inviare l'analisi alla pagina pubblica su GitHub")
    args = ap.parse_args(argv)

    host = cfg["live"]["host"]
    running = already_running(host, args.port)           # doppio avvio: niente errori oscuri, si apre la pagina che c'è già
    if running:
        print(f"L'app è già avviata: http://{host}:{args.port}  (non serve avviarla due volte)", flush=True)
        if args.open:
            webbrowser.open(f"http://{host}:{args.port}")
        return ALREADY_RUNNING
    if running is False:
        print(f"ERRORE: la porta {args.port} è occupata da un altro programma. Chiudilo oppure avvia con --port <numero>.",
              file=sys.stderr)
        return 2

    live_mt5 = args.source == "mt5"
    kw = ({"catalog": cfg["catalog"]["groups"], "local": load_local().get("instruments")} if live_mt5
          else {"data_dir": args.data_dir, "start": args.start, "speed": args.speed})
    if live_mt5:
        print("Leggo da MetaTrader 5 l'elenco di cambi, indici e materie prime…", flush=True)
    try:
        source = make_live_source(args.source, load_feeds(), instruments, **kw)
    except RuntimeError as e:
        print(f"ERRORE: {e}", file=sys.stderr)
        return 2
    followed_path = None
    if live_mt5:                                           # nomi e schede vengono dal terminale di chi usa l'app
        project, instruments = instruments, source.instruments
        if not instruments:
            print("ERRORE: nel terminale non ho trovato cambi, indici o materie prime. "
                  "Esegui \"Controlla MetaTrader.bat\" per vedere come il broker raggruppa i simboli.", file=sys.stderr)
            source.close()
            return 2
        limit = int(cfg["live"].get("max_followed", 12))
        if args.symbols:
            unknown = [s for s in args.symbols if s not in instruments]
            if unknown:
                print(f"ERRORE: simboli non presenti nel terminale: {', '.join(unknown)}", file=sys.stderr)
                source.close()
                return 2
        else:
            followed_path = ROOT / cfg["live"].get("followed_file", "data/seguiti.json")
            saved = [s for s in load_followed(followed_path) if s in instruments][:limit]
            args.symbols = saved or default_followed(instruments, project, limit)
        count = {label: sum(1 for v in instruments.values() if v["type"] == key) for key, label in LABELS.items()}
        print("Nel terminale: " + ", ".join(f"{n} {label.lower()}" for label, n in count.items())
              + f". Seguiti: {len(args.symbols)} (massimo {limit}); gli altri si aggiungono dalla pagina.", flush=True)
    elif not args.symbols:
        args.symbols = list(instruments)
    calendar = static = None
    if args.source == "mt5" and not args.no_calendar:
        calendar = CalendarService(cfg["news"])            # orologio reale: scarico, cache e scadenza
    elif args.source == "replay" and args.calendar:
        static = load_calendar(args.calendar)              # tempo simulato: solo calendari storici
    service = LiveService(source, args.symbols, cfg, persist=live_mt5, calendar=calendar, static_calendar=static,
                          instruments=instruments, catalog=live_mt5, followed_path=followed_path)
    stats = strategy_stats(ROOT / "reports", list(load_instruments()))
    service.start()
    explainer = Explainer(cfg["llm"])
    threading.Thread(target=explainer.warm_up, daemon=True).start()      # import lento: fuori dal primo clic
    publisher = None                                   # mai col replay: dati storici non vanno pubblicati come attuali
    if args.source == "mt5" and cfg["publish"]["enabled"] and not args.no_publish:
        problem = check_config(cfg["publish"])
        if problem:                                    # l'analisi locale funziona comunque
            print(f"ATTENZIONE: {problem}", flush=True)
        else:
            publisher = Publisher(service, stats, cfg["publish"])
            publisher.start()
    httpd = ThreadingHTTPServer((host, args.port), make_handler(service, stats, args.port, explainer, publisher))
    print(f"Fonte: {args.source}  |  simboli: {', '.join(args.symbols)}  |  http://{host}:{args.port}", flush=True)
    if publisher is not None:
        print(f"Pagina pubblica: {page_url(cfg['publish'])}  (PUBBLICA: chiunque abbia il link la vede)", flush=True)
    awake = args.source == "mt5" and cfg["live"].get("keep_awake", True) and keep_awake(True)
    if awake:
        print("Il computer resta sveglio finché questa finestra è aperta (lo schermo può spegnersi).", flush=True)
    if args.open:                                                          # il servizio è già in ascolto: la pagina trova risposta
        threading.Timer(0.5, webbrowser.open, args=(f"http://{host}:{args.port}",)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        if awake:
            keep_awake(False)
        if publisher is not None:
            publisher.stop()
        service.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
