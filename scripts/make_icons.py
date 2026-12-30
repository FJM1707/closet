"""Draw the app icons: a white hanger on the theme's plum-to-pink gradient.

Run: .venv/bin/python scripts/make_icons.py
Writes closet/static/icons/. The colors match --plum-800 and --pink-500 in
closet/static/theme.css; change both together.
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

PLUM = (60, 21, 70)      # --plum-800
PINK = (255, 46, 147)    # --pink-500
HANGER = (255, 255, 255)
OUT = Path(__file__).resolve().parent.parent / "closet" / "static" / "icons"
SCALE = 4  # draw big, then shrink for smooth edges


def gradient(size):
    """Diagonal plum (top left) to hot pink (bottom right)."""
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * (size - 1))
            t = t * t * (3 - 2 * t)  # ease, so the middle isn't muddy
            px[x, y] = tuple(round(a + (b - a) * t) for a, b in zip(PLUM, PINK))
    return img


def hanger(draw, s, fill=HANGER):
    """Hook, neck and a rounded triangle, in a square of side s."""
    w = round(s * 0.058)  # stroke width
    cx = s / 2

    def dot(x, y):
        draw.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=fill)

    # hook: starts at the tip on the left, curls over the top and comes
    # down to the bottom of its circle, straight above the neck.
    # PIL draws an arc's width inward from the box, so pad the box by w/2
    # to keep the stroke centred on radius r.
    r = s * 0.075
    hy = s * 0.34
    o = r + w / 2
    draw.arc((cx - o, hy - o, cx + o, hy + o), start=160, end=450, fill=fill, width=w)
    tip = (cx + r * math.cos(math.radians(160)), hy + r * math.sin(math.radians(160)))
    dot(*tip)
    apex = (cx, s * 0.47)
    draw.line([(cx, hy + r), apex], fill=fill, width=w)
    dot(cx, hy + r)
    # shoulders and bar
    left, right = (s * 0.15, s * 0.74), (s * 0.85, s * 0.74)
    draw.line([apex, left, right, apex], fill=fill, width=w, joint="curve")
    for p in (apex, left, right):
        dot(*p)


def make(size):
    big = size * SCALE
    bg = gradient(big)
    # soft shadow under the hanger
    shadow = Image.new("L", (big, big), 0)
    hanger(ImageDraw.Draw(shadow), big, fill=255)
    shadow = shadow.point(lambda v: 255 if v else 0).filter(ImageFilter.GaussianBlur(big * 0.012))
    dark = Image.new("RGB", (big, big), (40, 10, 45))
    offset = Image.new("L", (big, big), 0)
    offset.paste(shadow.point(lambda v: v * 0.35), (0, round(big * 0.012)))
    bg = Image.composite(dark, bg, offset)
    layer = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    hanger(ImageDraw.Draw(layer), big)
    bg = bg.convert("RGBA")
    bg.alpha_composite(layer)
    return bg.convert("RGB").resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    # 180: iPad/iPhone Home Screen; 512: other devices; 32: browser tab
    for size, name in ((180, "apple-touch-icon.png"), (512, "icon-512.png"), (32, "favicon-32.png")):
        make(size).save(OUT / name, optimize=True)
        print("wrote", OUT / name)
