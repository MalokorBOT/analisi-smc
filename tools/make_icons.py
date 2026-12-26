"""Genera le icone della pagina (schermata Home del telefono, scheda del browser).

    python tools/make_icons.py

Disegno fatto dal codice: tre candele su fondo scuro, con i colori del grafico. Richiede Pillow.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

WEB = Path(__file__).resolve().parent.parent / "web"
BG, UP, DOWN, LINE = (15, 18, 22), (38, 166, 154), (239, 83, 80), (240, 185, 11)
# candele: (centro x, minimo, massimo, apertura, chiusura) in frazioni del lato, y verso il basso
CANDLES = [(0.30, 0.74, 0.40, 0.68, 0.50), (0.50, 0.62, 0.30, 0.42, 0.56), (0.70, 0.60, 0.22, 0.54, 0.30)]


def icon(size: int, margin: float = 0.0) -> Image.Image:
    """`margin`: bordo vuoto in più, per le icone "maskable" che il telefono ritaglia a cerchio."""
    s = size * 4                                              # si disegna in grande e si riduce: bordi puliti
    img = Image.new("RGB", (s, s), BG)
    d = ImageDraw.Draw(img)
    f = lambda v: int(round((margin + v * (1 - 2 * margin)) * s))
    d.line([(f(0.16), f(0.40)), (f(0.84), f(0.40))], fill=LINE, width=max(2, s // 90))     # un livello di liquidità
    w = (1 - 2 * margin) * s * 0.11
    for cx, lo, hi, o, c in CANDLES:
        col = UP if c < o else DOWN
        x = f(cx)
        d.line([(x, f(hi)), (x, f(lo))], fill=col, width=max(2, s // 64))
        d.rectangle([x - w / 2, f(min(o, c)), x + w / 2, f(max(o, c))], fill=col)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    for name, size, margin in (("icon-192.png", 192, 0.0), ("icon-512.png", 512, 0.0),
                               ("icon-maskable-512.png", 512, 0.12), ("apple-touch-icon.png", 180, 0.04)):
        icon(size, margin).save(WEB / name, optimize=True)
        print(WEB / name)
    icon(64).save(WEB / "favicon.ico", sizes=[(32, 32), (16, 16)])
    print(WEB / "favicon.ico")


if __name__ == "__main__":
    main()
