"""Candele live dal terminale MetaTrader 5 aperto su questo computer.

Richiede: terminale MT5 installato e collegato a un conto (anche demo) e il pacchetto Python
`MetaTrader5`. Il connettore legge soltanto: non invia ordini e non usa nessuna funzione di trading.

Gli orari di MT5 sono nel fuso del server del broker, non in UTC: li converte `source_tz`
(feeds.yaml). L'ultimo tick serve da controllo: se dopo la conversione cade nel futuro,
il fuso dichiarato è sbagliato e il connettore si ferma invece di analizzare orari falsati.
"""
from __future__ import annotations

import subprocess
import sys
import time

import pandas as pd

from ..base import localize
from .mt5_catalog import build_catalog

FUTURE_TOLERANCE_S = 120     # oltre questo margine nel futuro il fuso dichiarato è sbagliato
FRESH_TICK_S = 600           # tick più recente di così: il controllo del fuso è conclusivo
# Eseguito in un processo a parte: chiede al terminale le stesse candele che poi chiederà il servizio.
WARM_UP = ("import sys, MetaTrader5 as m\n"
           "if m.initialize():\n"
           "    n = sys.argv[1]\n"
           "    m.symbol_select(n, True)\n"
           "    m.copy_rates_from_pos(n, m.TIMEFRAME_M5, 0, int(sys.argv[2]))\n"
           "    m.copy_rates_from_pos(n, m.TIMEFRAME_D1, 0, int(sys.argv[3]))\n"
           "    m.shutdown()\n")


class MT5Source:
    def __init__(self, feed_cfg: dict, instruments: dict, module=None):
        self.feed_cfg, self.instruments = feed_cfg, instruments
        self.source_tz = feed_cfg.get("source_tz", "NY+7")
        if module is None:
            try:
                import MetaTrader5 as module  # noqa: N813
            except ImportError as e:
                raise RuntimeError("Pacchetto MetaTrader5 non installato: esegui Installa.bat "
                                   "e apri il terminale MT5 collegato a un conto.") from e
        self.mt5 = module
        if not self.mt5.initialize():
            raise RuntimeError(f"Terminale MT5 non raggiungibile: {self.mt5.last_error()}. "
                               "Aprilo, accedi a un conto e riprova.")
        self._tz_check: dict[str, dict] = {}
        self.project: dict = instruments              # strumenti dei file del progetto (replay, backtest)
        self.has_catalog = False

    def load_catalog(self, groups: dict, local: dict | None = None) -> dict:
        """Da qui in poi gli strumenti sono quelli del terminale, coi nomi del terminale: cambi, indici, materie prime."""
        self._ensure_terminal()
        self.instruments = build_catalog(self.mt5.symbols_get(), groups, self.project, local)
        self.has_catalog = True
        return self.instruments

    def warm_up(self, symbol: str, bars: int, daily_bars: int, timeout: float = 60.0) -> None:
        """Fa scaricare al terminale lo storico di un simbolo mai aperto prima (anche 20-30 secondi).

        Finché il terminale scarica, la chiamata a MetaTrader5 tiene fermo tutto il programma che l'ha fatta:
        per questo la si fa da un processo a parte, così la pagina e gli altri strumenti continuano ad aggiornarsi.
        Legge soltanto, come il resto del connettore."""
        subprocess.run([sys.executable, "-c", WARM_UP, self._name(symbol), str(int(bars)), str(int(daily_bars))],
                       timeout=timeout, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _name(self, symbol: str) -> str:
        return self.instruments.get(symbol, {}).get("mt5_symbol", symbol)

    def now_ns(self) -> int:
        return time.time_ns()

    def _to_utc(self, server_seconds) -> pd.DatetimeIndex:
        return localize(pd.to_datetime(pd.Series(server_seconds), unit="s"), self.source_tz)

    def _check_tz(self, symbol: str, name: str) -> None:
        tick = self.mt5.symbol_info_tick(name)
        if tick is None:
            self._tz_check[symbol] = {"tz_check": "NON_VERIFICABILE", "tick_lag_s": None}
            return
        tick_utc = self._to_utc([int(tick.time)])[0]
        lag = int((pd.Timestamp(self.now_ns(), unit="ns", tz="UTC") - tick_utc).total_seconds())
        if lag < -FUTURE_TOLERANCE_S:
            raise RuntimeError(
                f"{symbol}: l'ultimo tick risulta {-lag} s nel futuro con source_tz={self.source_tz}. "
                "Il fuso del server del broker è diverso: imposta feeds.mt5_live.source_tz in config/local.yaml "
                "(\"Controlla MetaTrader.bat\" suggerisce il valore).")
        self._tz_check[symbol] = {"tz_check": "OK" if lag <= FRESH_TICK_S else "NON_VERIFICABILE", "tick_lag_s": lag}

    def _ensure_terminal(self) -> None:
        """Se il terminale è stato chiuso o riavviato il collegamento va rifatto: ci si prova a ogni lettura."""
        if self.mt5.terminal_info() is None and not self.mt5.initialize():
            raise RuntimeError(f"Terminale MT5 non raggiungibile: {self.mt5.last_error()}. "
                               "Aprilo e accedi a un conto: l'app si ricollega da sola.")

    def fetch(self, symbol: str, bars: int) -> pd.DataFrame:
        self._ensure_terminal()
        name = self._name(symbol)
        if not self.mt5.symbol_select(name, True):
            raise RuntimeError(f"{symbol}: il simbolo '{name}' non esiste nel terminale. "
                               "Sceglilo dalla pagina (Strumenti…): lì ci sono i nomi del tuo terminale.")
        rates = self.mt5.copy_rates_from_pos(name, self.mt5.TIMEFRAME_M5, 0, int(bars))
        if rates is None or len(rates) == 0:
            raise RuntimeError(f"{symbol}: nessuna candela da MT5 ({self.mt5.last_error()})")
        self._check_tz(symbol, name)
        df = pd.DataFrame(rates)
        point = float(self.instruments.get(symbol, {}).get("point", 0.0))
        out = pd.DataFrame({"time": self._to_utc(df["time"].to_numpy())})
        for c in ("open", "high", "low", "close"):
            out[c] = df[c].to_numpy(dtype="float64")
        out["volume"] = df["tick_volume"].to_numpy(dtype="float64") if "tick_volume" in df else 0.0
        if "spread" in df and point > 0:
            out["spread"] = df["spread"].to_numpy(dtype="float64") * point
        return out[out["time"].notna()]

    def daily_history(self, symbol: str, bars: int) -> pd.DataFrame | None:
        """Candele giornaliere native (anni di storia), per la struttura del 1D. None se il terminale non le dà."""
        tf = getattr(self.mt5, "TIMEFRAME_D1", None)
        if tf is None:
            return None
        self._ensure_terminal()
        rates = self.mt5.copy_rates_from_pos(self._name(symbol), tf, 0, int(bars))
        if rates is None or len(rates) == 0:
            return None
        df = pd.DataFrame(rates)
        out = pd.DataFrame({"time": self._to_utc(df["time"].to_numpy())})
        for c in ("open", "high", "low", "close"):
            out[c] = df[c].to_numpy(dtype="float64")
        return out[out["time"].notna()]

    def meta(self, symbol: str) -> dict:
        info = self.mt5.terminal_info()
        return {"feed_id": f"mt5:{self._name(symbol)}", "connector": "mt5_terminal", "mode": "LIVE",
                "terminal_connected": bool(getattr(info, "connected", False)),   # terminale collegato al server del broker
                "instrument_type": self.feed_cfg.get("instrument_type", "CFD"),
                "price_type": self.feed_cfg.get("price_type", "BID"), "source_tz": self.source_tz,
                **self._tz_check.get(symbol, {"tz_check": "NON_VERIFICABILE", "tick_lag_s": None})}

    def close(self) -> None:
        self.mt5.shutdown()
