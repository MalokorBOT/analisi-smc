"""Costruisce dist/Analisi-SMC.zip: i file del progetto così come sono nel repository, senza la sua storia.

  python tools/make_package.py
  python tools/make_package.py --cartella dist/pubblico     (stessi file in una cartella, per un repository pulito)

Contiene solo i file dell'ultimo commit (quindi mai config/local.yaml, dati, ambienti o copie di lavoro, né
modifiche non salvate), con i ritorni a capo così come sono nel repository, e
controlla sul pacchetto finito che i file di avvio abbiano i ritorni a capo di Windows.
"""
from __future__ import annotations

import io
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDER = "Analisi SMC"
STAMP = (2026, 1, 1, 12, 0, 0)        # data fissa: il pacchetto non porta gli orari del computer che lo crea


def committed() -> dict[str, bytes]:
    """I file dell'ultimo commit, byte per byte come li conserva git (senza conversioni di questo computer)."""
    raw = subprocess.run(["git", "-c", "core.autocrlf=false", "archive", "--format=zip", "HEAD"], cwd=ROOT,
                         capture_output=True, check=True).stdout
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        return {n: zf.read(n) for n in sorted(zf.namelist()) if not n.endswith("/")}


def export(folder: Path) -> int:
    """Rende la cartella uguale all'ultimo commit (la sua .git, se c'è, non si tocca): scrive e toglie."""
    files = committed()
    wanted = {folder / n for n in files}
    if folder.exists():
        for old in [p for p in folder.rglob("*") if p.is_file() and p.relative_to(folder).parts[0] != ".git"]:
            if old not in wanted:
                old.unlink()
    for name, data in files.items():
        dest = folder / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    return len(files)


def build(out: Path | None = None) -> Path:
    out = out or ROOT / "dist" / "Analisi-SMC.zip"
    files = committed()
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name, data in files.items():
            info = zipfile.ZipInfo(f"{FOLDER}/{name}", date_time=STAMP)
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            zf.writestr(info, data)
    with zipfile.ZipFile(out) as zf:
        for name in zf.namelist():
            if name.endswith(".bat"):
                data = zf.read(name)
                assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b""), f"{name}: ritorni a capo non di Windows"
    return out


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--cartella":
        print(f"{export(Path(sys.argv[2]).resolve())} file in {sys.argv[2]}")
        sys.exit(0)
    path = build()
    print(f"{path}  ({path.stat().st_size / 1024:.0f} KB)")
    sys.exit(0)
