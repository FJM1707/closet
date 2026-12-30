"""Outfit preview images: dressed on the body photo when there is one, else flat-lay.

FIT is also sent to the dress-up board (board.js), so both place pieces the
same way.
"""
import hashlib
import json
import math
from pathlib import Path

from PIL import Image

from . import images

# For each category: width = w x (shoulder|hip width); x = middle of `ref`;
# y = middle of `ref` + off x (shoulder width "sw" | shoulder-to-ankle "len");
# anchor says whether y is the piece's top edge, bottom edge or centre;
# tilt follows the shoulder or hip line.
FIT = {
    "top":       {"ref": "shoulder", "w": 1.55, "wref": "shoulder", "off": -0.18, "oref": "sw", "anchor": "top", "tilt": "shoulder"},
    "mid":       {"ref": "shoulder", "w": 1.70, "wref": "shoulder", "off": -0.20, "oref": "sw", "anchor": "top", "tilt": "shoulder"},
    "outer":     {"ref": "shoulder", "w": 1.85, "wref": "shoulder", "off": -0.22, "oref": "sw", "anchor": "top", "tilt": "shoulder"},
    "dress":     {"ref": "shoulder", "w": 1.45, "wref": "shoulder", "off": -0.15, "oref": "sw", "anchor": "top", "tilt": "shoulder"},
    "bottom":    {"ref": "hip", "w": 1.30, "wref": "hip", "off": -0.06, "oref": "len", "anchor": "top", "tilt": "hip"},
    "shoes":     {"ref": "ankle", "w": 1.20, "wref": "hip", "off": 0.07, "oref": "len", "anchor": "bottom", "tilt": None},
    "accessory": {"ref": "shoulder", "w": 0.45, "wref": "shoulder", "off": 0.30, "oref": "sw", "anchor": "center", "tilt": None},
}
# Drawing order, bottom to top.
STACK = ("shoes", "bottom", "base", "mid", "outer")
OUT_HEIGHT = 720
RENDER_VERSION = 2  # 2: transparent background (the page's stage shows through)


def fit(cat, aspect, lm, W, H):
    """Same maths as fit() in board.js. Returns (cx, cy, width, rotation_deg)."""
    P = {k: (v[0] * W, v[1] * H) for k, v in lm.items()}

    def mid(name):
        a, b = P[f"{name}_l"], P[f"{name}_r"]
        return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)

    def width(name):
        return math.dist(P[f"{name}_l"], P[f"{name}_r"])

    def tilt(name):
        a, b = P[f"{name}_l"], P[f"{name}_r"]
        return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))

    f = FIT.get(cat, FIT["accessory"])
    sw = width("shoulder")
    length = mid("ankle")[1] - mid("shoulder")[1]
    x, y = mid(f["ref"])
    y += f["off"] * (sw if f["oref"] == "sw" else length)
    w = f["w"] * width(f["wref"])
    h = w * aspect
    cy = y + h / 2 if f["anchor"] == "top" else y - h / 2 if f["anchor"] == "bottom" else y
    return x, cy, w, tilt(f["tilt"]) if f["tilt"] else 0.0


def piece_image(media_dir, item):
    p = images.paths(media_dir, item["image_id"])
    if item["use_cutout"] and item["bg_status"] == "done" and p["cutout"].exists():
        return Image.open(p["cutout"]).convert("RGBA")
    return Image.open(p["original"]).convert("RGBA")


def cache_key(outfit, body, show_outer):
    parts = [RENDER_VERSION, show_outer]
    for slot in STACK:
        it = outfit.get(slot)
        parts.append([slot, it["image_id"], it["updated_at"]] if it else [slot, None])
    if body is not None:
        parts.append([body["image_id"], body["updated_at"], body["landmarks"]])
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]


def _on_body(outfit, body, media_dir, show_outer):
    p = images.paths(media_dir, body["image_id"])
    src = p["cutout"] if body["use_cutout"] and body["bg_status"] == "done" else p["original"]
    base = Image.open(src).convert("RGBA")
    W, H = base.size
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    canvas.alpha_composite(base)
    lm = json.loads(body["landmarks"])
    for slot in STACK:
        it = outfit.get(slot)
        if it is None or (slot == "outer" and not show_outer):
            continue
        im = piece_image(media_dir, it)
        cx, cy, w, rot = fit(it["category"], im.height / im.width, lm, W, H)
        im = im.resize((max(1, round(w)), max(1, round(w * im.height / im.width))), Image.LANCZOS)
        if rot:
            im = im.rotate(-rot, resample=Image.BICUBIC, expand=True)
        canvas.alpha_composite(im, (round(cx - im.width / 2), round(cy - im.height / 2)))
    # Crop to the person (head to feet) with a margin.
    ys = [v[1] * H for v in lm.values()]
    top = max(0, int(min(ys) - (max(ys) - min(ys)) * 0.45))
    bottom = min(H, int(max(ys) + (max(ys) - min(ys)) * 0.12))
    canvas = canvas.crop((0, top, W, bottom))
    return canvas


def _flat_lay(outfit, media_dir, show_outer):
    W, H = 600, 800
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    is_dress = outfit["base"] is not None and outfit["base"]["category"] == "dress"
    side = [outfit.get("mid")] + ([outfit.get("outer")] if show_outer else [])
    side = [s for s in side if s is not None]
    left_w = W * (0.62 if side else 1.0)
    cells = []
    if is_dress:
        cells.append((outfit["base"], (0, 0, left_w, H * 0.78)))
    else:
        cells.append((outfit.get("bottom"), (0, H * 0.36, left_w, H * 0.78)))
        cells.append((outfit.get("base"), (0, 0, left_w, H * 0.40)))
    for i, it in enumerate(side):
        h = H * 0.78 / len(side)
        cells.append((it, (left_w, i * h, W, (i + 1) * h)))
    cells.insert(0, (outfit.get("shoes"), (W * 0.2, H * 0.78, W * 0.8, H)))
    for it, (x0, y0, x1, y1) in cells:
        if it is None:
            continue
        im = piece_image(media_dir, it)
        bw, bh = (x1 - x0) * 0.92, (y1 - y0) * 0.92
        s = min(bw / im.width, bh / im.height)
        im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
        canvas.alpha_composite(im, (round((x0 + x1 - im.width) / 2), round((y0 + y1 - im.height) / 2)))
    return canvas


def render(outfit, body, media_dir: Path, cache_dir: Path, show_outer=True):
    """Return the path of a cached WebP preview of the outfit."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{cache_key(outfit, body, show_outer)}.webp"
    if path.exists():
        return path
    if body is not None and body["landmarks"]:
        img = _on_body(outfit, body, media_dir, show_outer)
    else:
        img = _flat_lay(outfit, media_dir, show_outer)
    img.thumbnail((OUT_HEIGHT, OUT_HEIGHT))
    tmp = path.with_suffix(".tmp")
    img.save(tmp, "WEBP", quality=82)
    tmp.rename(path)
    return path
