"""Registro delle strategie. Ogni modulo espone NAME e generate(ctx) -> list[Setup]."""
from __future__ import annotations

from ..context import Context
from . import strategy_a, strategy_b, strategy_d
from .base import Setup

MODULES = {m.NAME: m for m in (strategy_a, strategy_b, strategy_d)}


def generate_all(ctx: Context) -> list[Setup]:
    out: list[Setup] = []
    for name, mod in MODULES.items():
        if ctx.cfg["strategies"][name].get("enabled", True):
            out += mod.generate(ctx)
    return sorted(out, key=lambda s: (s.armed_at, s.id))
