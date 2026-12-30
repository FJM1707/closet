"""Local item analysis: main color (always) and clothing type (CLIP, if installed).

Runs in the background worker after background removal. Everything is
computed on this machine from files in models/.
"""
import json
import logging
import math

import numpy as np
from PIL import Image

from . import attributes as A
from . import images

log = logging.getLogger("closet.analyze")

CLIP_FILES = ("vision_model_quantized.onnx", "text_model_quantized.onnx", "tokenizer.json")
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)


# ------------------------------------------------------------------ color

def _srgb_to_lab(rgb):
    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(float(c)) for c in rgb)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


_PALETTE_LAB = [(key, _srgb_to_lab(rgb)) for key, _, rgb in A.COLORS]


def nearest_color(rgb):
    lab = _srgb_to_lab(rgb)
    return min(_PALETTE_LAB, key=lambda kv: math.dist(lab, kv[1]))[0]


def dominant_rgb(img, masked=True):
    """Most common color of the item.

    masked=True: use the non-transparent pixels of a cutout. Otherwise (or if
    the mask is nearly empty) use the middle of the photo.
    """
    img = img.convert("RGBA")
    img.thumbnail((96, 96))
    data = list(img.get_flattened_data())
    fg = [p[:3] for p in data if p[3] >= 128] if masked else []
    if len(fg) < 30:
        w, h = img.size
        box = img.crop((w // 5, h // 5, w - w // 5, h - h // 5)).convert("RGB")
        fg = list(box.get_flattened_data())
    strip = Image.new("RGB", (len(fg), 1))
    strip.putdata(fg)
    q = strip.quantize(colors=5, method=Image.Quantize.MEDIANCUT)
    counts = sorted(q.getcolors(), reverse=True)
    pal = q.getpalette()
    idx = counts[0][1]
    return tuple(pal[idx * 3: idx * 3 + 3])


# ------------------------------------------------------------------ type

class TypeClassifier:
    """Zero-shot CLIP: compares the photo with a text prompt for each type."""

    def __init__(self, clip_dir):
        self.dir = clip_dir
        self.vision = None
        self.text_emb = None  # {type: unit vector}

    def available(self):
        return all((self.dir / f).exists() for f in CLIP_FILES)

    def _load(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        opts = ort.SessionOptions()
        opts.enable_cpu_mem_arena = False
        opts.intra_op_num_threads = 2
        prov = ["CPUExecutionProvider"]
        self.vision = ort.InferenceSession(str(self.dir / CLIP_FILES[0]), opts, providers=prov)

        cache_path = self.dir / "text_cache.json"
        try:
            cache = json.loads(cache_path.read_text())
        except (OSError, ValueError):
            cache = {}
        prompts = {t: [tpl.format(A.type_prompt_name(t)) for tpl in A.PROMPTS]
                   for names in A.TYPE_NAMES.values() for t in names}
        missing = [p for ps in prompts.values() for p in ps if p not in cache]
        if missing:
            text = ort.InferenceSession(str(self.dir / CLIP_FILES[1]), opts, providers=prov)
            tok = Tokenizer.from_file(str(self.dir / CLIP_FILES[2]))
            for p in missing:
                ids = np.array([tok.encode(p).ids[:77]], dtype=np.int64)
                cache[p] = text.run(None, {"input_ids": ids})[0][0].tolist()
            del text
            try:
                cache_path.write_text(json.dumps(cache))
            except OSError:
                pass
        self.text_emb = {}
        for t, ps in prompts.items():
            v = np.mean([np.array(cache[p], dtype=np.float32) for p in ps], axis=0)
            self.text_emb[t] = v / np.linalg.norm(v)

    def unload(self):
        self.vision = None
        self.text_emb = None

    def image_embedding(self, img):
        img = img.convert("RGB")
        w, h = img.size
        s = 224 / min(w, h)
        img = img.resize((max(224, round(w * s)), max(224, round(h * s))), Image.BICUBIC)
        w, h = img.size
        left, top = (w - 224) // 2, (h - 224) // 2
        img = img.crop((left, top, left + 224, top + 224))
        x = (np.asarray(img, dtype=np.float32) / 255 - MEAN) / STD
        x = x.transpose(2, 0, 1)[None]
        e = self.vision.run(None, {"pixel_values": x})[0][0]
        return e / np.linalg.norm(e)

    def suggest(self, img):
        """Returns {"by_category": {cat: [type, prob]}, "best": [type, cat, prob]}."""
        if self.vision is None:
            self._load()
        e = self.image_embedding(img)
        by_cat, best = {}, None
        for cat, names in A.TYPE_NAMES.items():
            logits = np.array([100 * float(e @ self.text_emb[t]) for t in names])
            p = np.exp(logits - logits.max())
            p /= p.sum()
            i = int(p.argmax())
            by_cat[cat] = [names[i], round(float(p[i]), 3)]
            score = float(logits[i])
            if best is None or score > best[3]:
                best = [names[i], cat, round(float(p[i]), 3), score]
        return {"by_category": by_cat, "best": best[:3]}


def on_white(rgba):
    flat = Image.new("RGB", rgba.size, (255, 255, 255))
    flat.paste(rgba, mask=rgba.getchannel("A"))
    return flat


def analyze_item(media_dir, image_id, use_cutout_file, classifier):
    """Returns (color_key, hex, type_suggestions or None)."""
    p = images.paths(media_dir, image_id)
    masked = bool(use_cutout_file and p["cutout"].exists())
    if masked:
        with Image.open(p["cutout"]) as im:
            rgba = im.convert("RGBA")
        rgb_for_type = on_white(rgba)
    else:
        with Image.open(p["original"]) as im:
            rgba = im.convert("RGBA")  # opaque: dominant_rgb uses the centre
        rgb_for_type = rgba.convert("RGB")
    dom = dominant_rgb(rgba, masked)
    color = nearest_color(dom)
    hexval = "#%02x%02x%02x" % dom

    types = None
    if classifier is not None and classifier.available():
        types = classifier.suggest(rgb_for_type)
    return color, hexval, types
