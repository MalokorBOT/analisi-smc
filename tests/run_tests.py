"""Esegue i test senza pytest:  python tests/run_tests.py

Con pytest installato funziona anche:  python -m pytest
"""
from __future__ import annotations

import importlib
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["SMC_NO_LOCAL_CONFIG"] = "1"      # i test non dipendono dalle impostazioni di chi ha installato l'app
sys.path.insert(0, str(ROOT))


def main() -> int:
    failed = total = 0
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        mod = importlib.import_module(f"tests.{path.stem}")
        for name in [n for n in dir(mod) if n.startswith("test_") and callable(getattr(mod, n))]:
            total += 1
            t0 = time.perf_counter()
            try:
                getattr(mod, name)()
                print(f"ok    {path.stem}.{name}  ({time.perf_counter() - t0:.2f}s)")
            except Exception:
                failed += 1
                print(f"FAIL  {path.stem}.{name}")
                traceback.print_exc()
    print(f"\n{total - failed}/{total} test superati")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
