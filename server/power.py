"""Tiene sveglio il computer mentre il servizio gira (solo Windows).

La pagina pubblica riceve i dati da questo computer: se va in sospensione gli invii si fermano.
La richiesta vale solo finché il processo è vivo e non cambia nessuna impostazione di Windows:
ferma la sospensione automatica per inattività, non lo spegnimento dello schermo, né la sospensione
chiesta a mano o chiudendo il coperchio di un portatile.
"""
from __future__ import annotations

import sys

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def keep_awake(on: bool = True) -> bool:
    """True se la richiesta è stata accettata. Va chiamata dal thread che resta vivo (quello principale)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags)))
    except Exception:
        return False
