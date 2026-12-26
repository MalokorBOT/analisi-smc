"""Servizio live: interroga la fonte, ricalcola il contesto a ogni candela chiusa e tiene pronto lo snapshot.

Tutta l'analisi resta nel motore (engine/): qui c'è solo orchestrazione. Il grafico riceve gli
stessi array normalizzati che usa il motore, quindi ciò che si vede è ciò che è stato calcolato.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from engine.config import load_config, load_instruments
from engine.context import Context, build_context
from engine.pipeline import _digits, snapshot
from engine.strategies import generate_all
from engine.tfdata import NS, iso, tf_ns
from normalizers.ohlc import normalize
from normalizers.quality import measure_quiet_hours
from store import parquet_store


@dataclass
class SymbolState:
    symbol: str
    ctx: Context | None = None
    setups: list = field(default_factory=list)
    snapshot: dict | None = None
    last_close: int = 0
    version: int = 0            # cresce a ogni nuova candela chiusa: il grafico ricarica solo allora
    build_ms: int = 0
    error: str | None = None


SPREAD_PERCENTILE = 75       # spread "normale": tre candele su quattro stanno sotto


def load_followed(path: Path | None) -> list[str]:
    """Strumenti scelti dalla pagina in un avvio precedente. File assente o illeggibile: nessuno."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return [str(s) for s in data["symbols"]]
    except Exception:
        return []


class LiveService:
    def __init__(self, source, symbols: list[str], cfg: dict | None = None, persist: bool = False,
                 calendar=None, static_calendar=None, instruments: dict | None = None,
                 catalog: bool = False, followed_path: Path | None = None):
        """`calendar`: CalendarService con orologio reale (live). `static_calendar`: calendario storico (replay).
        `instruments`: schede degli strumenti; senza, quelle dei file del progetto.
        `catalog`: le schede vengono dal terminale: l'elenco seguito si cambia dalla pagina (`follow`, `unfollow`)
        e ciò che il terminale non dichiara (spread normale, pause giornaliere) si misura sulle sue candele.
        `followed_path`: dove ricordare l'elenco seguito tra un avvio e l'altro."""
        self.source, self.symbols = source, list(symbols)
        self.calendar, self.static_calendar = calendar, static_calendar
        self.cfg = cfg or load_config()
        self.instruments = instruments if instruments is not None else load_instruments()
        self.persist = persist
        self.catalog_mode, self.followed_path = bool(catalog), followed_path
        self.states = {s: SymbolState(s) for s in self.symbols}
        self._measured: set[str] = set()
        self._warming: set[str] = set()                   # strumenti appena aggiunti: la fonte sta scaricando lo storico
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ elenco seguito
    def catalog(self) -> dict:
        """Tutti gli strumenti disponibili, per la scelta nella pagina. Vuoto se l'elenco è fisso."""
        if not self.catalog_mode:
            return {"editable": False, "max_followed": len(self.symbols), "symbols": []}
        with self._lock:
            followed = set(self.symbols)
        return {"editable": True, "max_followed": int(self.cfg["live"].get("max_followed", 12)),
                "symbols": [{"name": n, "type": v.get("type"), "description": v.get("description", ""),
                             "followed": n in followed} for n, v in self.instruments.items()]}

    def follow(self, symbol: str) -> list[str]:
        """Aggiunge uno strumento del catalogo a quelli analizzati. Già seguito: non cambia nulla."""
        if not self.catalog_mode:
            raise ValueError("Con questa fonte l'elenco degli strumenti è fisso")
        if symbol not in self.instruments:
            raise KeyError(f"Strumento non presente nel terminale: {symbol}")
        limit = int(self.cfg["live"].get("max_followed", 12))
        warm = False
        with self._lock:
            if symbol not in self.states:
                if len(self.symbols) >= limit:
                    raise ValueError(f"Segui già {limit} strumenti, il massimo: togline uno prima di aggiungere {symbol}")
                self.symbols.append(symbol)
                self.states[symbol] = SymbolState(symbol)
                warm = hasattr(self.source, "warm_up")
                if warm:
                    self._warming.add(symbol)
            out = list(self.symbols)
        self._save_followed(out)
        if warm:                                         # lo storico si scarica a parte: intanto il resto continua
            threading.Thread(target=self._warm, args=(symbol,), name=f"warm-{symbol}", daemon=True).start()
        else:
            self._wake.set()                             # si analizza subito, senza aspettare il prossimo giro
        return out

    def _warm(self, symbol: str) -> None:
        live = self.cfg["live"]
        try:
            self.source.warm_up(symbol, int(live["lookback_bars"]), int(live.get("daily_history_bars", 1500)))
        except Exception as e:                           # non riuscito: lo storico lo scaricherà la prima analisi
            print(f"[{symbol}] preparazione dello storico non riuscita: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        finally:
            with self._lock:
                self._warming.discard(symbol)
            self._wake.set()

    def unfollow(self, symbol: str) -> list[str]:
        if not self.catalog_mode:
            raise ValueError("Con questa fonte l'elenco degli strumenti è fisso")
        with self._lock:
            if symbol in self.states:
                if len(self.symbols) <= 1:
                    raise ValueError("Deve restare almeno uno strumento: aggiungine un altro prima di togliere questo")
                self.symbols.remove(symbol)
                del self.states[symbol]
                self._measured.discard(symbol)
                self._warming.discard(symbol)
            out = list(self.symbols)
        self._save_followed(out)
        return out

    def _save_followed(self, symbols: list[str]) -> None:
        if self.followed_path is None:
            return
        try:
            path = Path(self.followed_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"symbols": symbols}, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as e:                              # la scelta vale comunque fino alla chiusura
            print(f"Elenco degli strumenti non salvato: {e}", file=sys.stderr, flush=True)

    def _instrument(self, symbol: str, df: pd.DataFrame) -> dict:
        """Scheda dello strumento. Col catalogo del terminale, alla prima analisi si misura sulle sue candele
        ciò che non è impostato: lo spread normale e le fasce orarie in cui lo strumento è abitualmente fermo."""
        inst = self.instruments.get(symbol, {})
        if not self.catalog_mode or symbol in self._measured:
            return inst
        if not inst.get("spread_typical") and "spread" in df:
            sp = df["spread"].to_numpy(dtype="float64")
            sp = sp[np.isfinite(sp) & (sp > 0)]
            if sp.size:
                inst["spread_typical"] = float(round(float(np.percentile(sp, SPREAD_PERCENTILE)), 10))
                inst["spread_source"] = "MISURATO"
        if "quiet_hours_ny" not in inst:
            inst["quiet_hours_ny"] = measure_quiet_hours(df.index.as_unit("ns").asi8, tf_ns(self.cfg["base_tf"]))
        inst["spread_required"] = True                    # senza uno spread di riferimento non si dà un via libera
        self._measured.add(symbol)
        return inst

    # ------------------------------------------------------------------ aggiornamento
    def _closed_candles(self, symbol: str) -> tuple[pd.DataFrame, dict, dict, int]:
        live, base_tf = self.cfg["live"], self.cfg["base_tf"]
        raw = self.source.fetch(symbol, int(live["lookback_bars"]))
        now = int(self.source.now_ns())
        df, report = normalize(raw, base_tf, self.cfg["quality"]["drop_flat_zero_volume"])
        df = df[df.index.as_unit("ns").asi8 + tf_ns(base_tf) <= now]      # mai la candela in formazione
        meta = self.source.meta(symbol)
        meta.update({"provider_symbol": symbol, "base_tf": base_tf, "day_boundary": "17:00 America/New_York",
                     "resampled_tfs": [tf for tf in self.cfg["timeframes"] if tf != base_tf]})
        if self.persist and len(df):
            old = parquet_store.load(meta["feed_id"], symbol, base_tf)
            if old is not None and len(old):
                df = pd.concat([old[old.index < df.index[0]], df])
            df = df.tail(int(live["lookback_bars"]))
        return df, meta, report, now

    def refresh(self, symbol: str) -> bool:
        """Aggiorna un simbolo. True se è arrivata una nuova candela chiusa."""
        st = self.states.get(symbol)
        if st is None or self._warming:
            # Tolto dall'elenco, oppure il terminale sta scaricando uno storico nuovo: finché scarica mette in coda
            # ogni altra lettura (misurato: 16 secondi), e una lettura in coda tiene ferma anche la pagina.
            # Per quei secondi non si legge nulla; l'ultima analisi resta valida, le candele durano 5 minuti.
            return False
        try:
            df, meta, report, now = self._closed_candles(symbol)
            if df.empty:
                raise RuntimeError("la fonte non ha restituito candele chiuse")
            base_tf = self.cfg["base_tf"]
            last_close = int(df.index.as_unit("ns").asi8[-1]) + tf_ns(base_tf)
            changed = st.ctx is None or last_close != st.last_close
            if changed:
                t0 = time.perf_counter()
                ctx = build_context(df, symbol, self.cfg, self._instrument(symbol, df), meta, report,
                                    daily_history=self._daily_history(symbol, now))
                setups = generate_all(ctx)
                build_ms = int(1000 * (time.perf_counter() - t0))
                if self.persist:
                    parquet_store.save(df, meta["feed_id"], symbol, base_tf)
            else:
                ctx, setups, build_ms = st.ctx, st.setups, st.build_ms
                ctx.feed = meta                                         # i controlli della fonte cambiano nel tempo
            feed = self._news_feed()
            snap = snapshot(ctx, None, feed, now=now, setups=setups, live=True,
                            check_news_age=self.calendar is not None)      # lo storico non ha una freschezza
            with self._lock:
                st.ctx, st.setups, st.snapshot, st.last_close = ctx, setups, snap, last_close
                st.build_ms, st.error = build_ms, None
                st.version += int(changed)
            return changed
        except Exception as e:  # la fonte può cadere: l'errore si mostra, il servizio resta in piedi
            msg = f"{type(e).__name__}: {e}"
            blocked = self._blocked_snapshot(st, msg)
            with self._lock:
                first = st.error is None
                st.error = msg
                if blocked is not None:
                    st.snapshot = blocked
            if first:                                   # una riga alla prima caduta, non a ogni tentativo
                print(f"[{symbol}] fonte in errore: {st.error}", file=sys.stderr, flush=True)
                if not isinstance(e, (RuntimeError, OSError)):
                    traceback.print_exc()
            return False

    def _daily_history(self, symbol: str, now: int) -> pd.DataFrame | None:
        """Storia giornaliera nativa della fonte, se la offre. Un errore qui non ferma l'analisi:
        il 1D resta calcolato sulle sole candele base e lo snapshot dice su quanti giorni poggia."""
        fn = getattr(self.source, "daily_history", None)
        if fn is None:
            return None
        try:
            raw = fn(symbol, int(self.cfg["live"].get("daily_history_bars", 1500)))
            if raw is None or not len(raw):
                return None
            idx = pd.DatetimeIndex(pd.to_datetime(raw["time"], utc=True)).as_unit("ns")
            df = raw[["open", "high", "low", "close"]].astype("float64").set_axis(idx)
            df.index.name = "ts"
            df = df[~df.index.duplicated()].sort_index()
            return df[df.index.asi8 + tf_ns("1D") <= now]            # solo giornate già chiuse
        except Exception as e:
            print(f"[{symbol}] storia giornaliera non disponibile: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            return None

    def _blocked_snapshot(self, st: SymbolState, msg: str) -> dict | None:
        """Fonte in errore: l'ultima analisi resta visibile ma non può dare un via libera.
        Si ricalcola sull'ultimo contesto con l'orologio di adesso; se anche questo fallisce,
        si blocca il verdetto dell'ultimo snapshot."""
        if st.ctx is None:
            return None
        try:
            try:
                now = int(self.source.now_ns())
            except Exception:
                now = time.time_ns()
            return snapshot(st.ctx, None, self._news_feed(), now=now, setups=st.setups, live=True,
                            check_news_age=self.calendar is not None, source_error=msg)
        except Exception:
            old = dict(st.snapshot or {})
            if not old:
                return None
            old["verdict"] = {"state": "NO_TRADE", "reasons": ["FONTE_IN_ERRORE"]}
            old["setups"] = [{**s, "state": "IN_ATTESA" if s["state"] == "IN_ATTESA" else "NO_TRADE",
                              "blocking_reasons": [*s.get("blocking_reasons", []), "FONTE_IN_ERRORE"]}
                             for s in old.get("setups", [])]
            old["live"] = {**(old.get("live") or {}), "source_error": msg}
            return old

    def _news_feed(self):
        return self.calendar.best() if self.calendar is not None else self.static_calendar

    def refresh_all(self) -> None:
        if self.calendar is not None:
            self.calendar.refresh_if_due()
        with self._lock:
            symbols = list(self.symbols)
        for s in symbols:
            if self._stop.is_set():
                return
            self.refresh(s)

    def start(self) -> None:
        def loop():
            while not self._stop.is_set():
                self._wake.clear()
                self.refresh_all()
                self._wake.wait(float(self.cfg["live"]["poll_seconds"]))     # `follow` e `stop` interrompono l'attesa
        self._thread = threading.Thread(target=loop, name="live-service", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.source.close()

    # ------------------------------------------------------------------ lettura
    def _state(self, symbol: str) -> SymbolState:
        st = self.states.get(symbol)
        if st is None:
            raise KeyError(f"Simbolo non servito: {symbol}")
        return st

    def status(self) -> dict:
        with self._lock:
            out = {}
            for s in self.symbols:
                st = self.states[s]
                snap = st.snapshot or {}
                out[s] = {"ready": st.snapshot is not None, "version": st.version, "error": st.error,
                          "warming": s in self._warming,
                          "build_ms": st.build_ms, "last_close": iso(st.last_close) if st.last_close else None,
                          "verdict": (snap.get("verdict") or {}).get("state"), "live": snap.get("live"),
                          "news_status": snap.get("news_status"),
                          "mode": (snap.get("data_source") or {}).get("mode")}
        cal = self.calendar.status() if self.calendar is not None else {
            "active_source": self.static_calendar.source if self.static_calendar is not None else None, "sources": []}
        return {"symbols": out, "timeframes": self.cfg["timeframes"], "base_tf": self.cfg["base_tf"],
                "poll_seconds": self.cfg["live"]["poll_seconds"], "calendar": cal,
                "catalog": self.catalog_mode}

    def snapshot(self, symbol: str) -> dict:
        st = self._state(symbol)
        with self._lock:
            if st.snapshot is None:
                raise LookupError(st.error or "Analisi non ancora pronta")
            return st.snapshot

    def chart(self, symbol: str, tf: str, limit: int = 1500) -> dict:
        """Candele del timeframe scelto più swing, eventi di struttura e doji, tutti già noti all'ultima chiusura."""
        st = self._state(symbol)
        if tf not in self.cfg["timeframes"]:
            raise KeyError(f"Timeframe non servito: {tf}")
        with self._lock:
            ctx, T, version = st.ctx, st.last_close, st.version
        if ctx is None:
            raise LookupError(st.error or "Analisi non ancora pronta")
        d = ctx.tfs[tf]
        n = len(d)
        a = max(0, n - max(10, min(int(limit), 5000)))
        nd = _digits(ctx.instrument)
        r = lambda arr: np.round(arr[a:], nd).tolist()
        sec = lambda t: int(int(t) // NS)
        candles = [{"time": t, "open": o, "high": h, "low": lo, "close": c}
                   for t, o, h, lo, c in zip((d.ts[a:] // NS).tolist(), r(d.o), r(d.h), r(d.l), r(d.c))]
        if candles and int(d.ct[-1]) > T:
            candles[-1]["forming"] = True                               # candela HTF ancora aperta, fatta di 5m chiuse
        t_min = int(d.ts[a]) if n else 0
        swings = [{"time": sec(s.ts), "price": round(s.price, nd), "kind": s.kind}
                  for s in ctx.swings[tf] if s.confirmed_at <= T and s.ts >= t_min]
        events = [{"id": e.id, "type": e.type, "direction": e.direction, "time": sec(e.ts), "price": round(e.price, nd),
                   "from_time": sec(d.ts[max(e.broken_idx, a)]), "displacement": bool(e.displacement)}
                  for e in ctx.structure[tf].events if e.confirmed_at <= T and e.ts >= t_min]
        dojis = [{"id": x.id, "time": sec(x.ts), "kind": x.kind, "cluster": bool(x.cluster)}
                 for x in ctx.dojis.get(tf, ()) if x.confirmed_at <= T and x.ts >= t_min]
        news = []
        feed = self._news_feed()
        if feed is not None and len(feed.events) and n:                 # news già uscite, solo per le valute dello strumento
            ev = feed.events
            m = (ev["currency"].isin(ctx.instrument.get("currencies", [])) & ev["impact"].isin(self.cfg["news"]["impact"])
                 & (ev["time_ns"] >= t_min) & (ev["time_ns"] <= T))
            merged: dict = {}                                            # news contemporanee sulla stessa valuta: un solo segno
            for r in ev[m].itertuples():
                merged.setdefault((sec(r.time_ns), r.currency), []).append(r.title)
            news = [{"time": k[0], "currency": k[1], "title": " · ".join(v)} for k, v in merged.items()]
        return {"symbol": symbol, "tf": tf, "version": version, "digits": nd, "point": ctx.instrument.get("point"),
                "as_of": iso(T), "candles": candles, "swings": swings, "events": events, "dojis": dojis, "news": news}
