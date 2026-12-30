"""Photo ingest (HEIC/JPEG/PNG -> clean JPEG + thumbnail) and cutout creation."""
import re
import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 60_000_000  # decompression-bomb guard

ORIGINAL_EDGE = 2048
THUMB_EDGE = 480
MEDIA_SUBDIRS = ("originals", "thumbs", "cutouts")
IMAGE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
MEDIA_NAME_RE = re.compile(r"^[0-9a-f]{32}(_t)?\.(jpg|webp)$")

# A cutout is rejected (original kept) if the foreground covers less than
# MIN_FG or more than MAX_FG of the photo: the model found nothing, or
# couldn't separate the item from the background.
MIN_FG = 0.01
MAX_FG = 0.97


class BadImage(Exception):
    pass


class CutoutFailed(Exception):
    pass


def ensure_dirs(media_dir: Path):
    for sub in MEDIA_SUBDIRS:
        (media_dir / sub).mkdir(parents=True, exist_ok=True)


def paths(media_dir: Path, image_id: str) -> dict:
    if not IMAGE_ID_RE.match(image_id):
        raise ValueError("bad image id")
    return {
        "original": media_dir / "originals" / f"{image_id}.jpg",
        "thumb": media_dir / "thumbs" / f"{image_id}.jpg",
        "cutout": media_dir / "cutouts" / f"{image_id}.webp",
        "cutout_thumb": media_dir / "cutouts" / f"{image_id}_t.webp",
    }


def remove_files(media_dir: Path, image_id: str, cutouts_only=False):
    for key, path in paths(media_dir, image_id).items():
        if cutouts_only and not key.startswith("cutout"):
            continue
        path.unlink(missing_ok=True)


def _to_rgb(img):
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        return flat
    return img.convert("RGB")


def ingest(stream, media_dir: Path):
    """Decode an uploaded photo, save a metadata-free JPEG and a thumbnail.

    Returns (image_id, width, height). Raises BadImage if it can't be read.
    """
    try:
        with Image.open(stream) as src:
            img = _to_rgb(src)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as e:
        raise BadImage(str(e)) from e

    img.thumbnail((ORIGINAL_EDGE, ORIGINAL_EDGE), Image.LANCZOS)
    image_id = uuid.uuid4().hex
    p = paths(media_dir, image_id)
    # No exif= argument, so all metadata (including GPS) is dropped.
    img.save(p["original"], "JPEG", quality=88, optimize=True)
    thumb = img.copy()
    thumb.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.LANCZOS)
    thumb.save(p["thumb"], "JPEG", quality=80, optimize=True)
    return image_id, img.width, img.height


def make_cutout(media_dir: Path, image_id: str, remove_fn, crop=True):
    """Run background removal on the stored original and save WebP cutouts.

    remove_fn takes a PIL RGB image and returns an RGBA image.
    crop=False keeps the full frame, so points marked on the original line up
    with the cutout (used for body photos).
    Raises CutoutFailed when the result isn't usable.
    """
    p = paths(media_dir, image_id)
    with Image.open(p["original"]) as img:
        img.load()
        rgba = remove_fn(img.convert("RGB")).convert("RGBA")

    alpha = rgba.getchannel("A")
    hist = alpha.histogram()
    fg = sum(hist[128:]) / (rgba.width * rgba.height)
    if fg < MIN_FG:
        raise CutoutFailed("No item found in the photo.")
    if fg > MAX_FG:
        raise CutoutFailed("Couldn't separate the item from the background.")

    if crop:
        bbox = alpha.point(lambda v: 255 if v >= 16 else 0).getbbox()
        pad = int(max(rgba.size) * 0.02)
        left, top, right, bottom = bbox
        rgba = rgba.crop((
            max(0, left - pad), max(0, top - pad),
            min(rgba.width, right + pad), min(rgba.height, bottom + pad),
        ))

    rgba.save(p["cutout"], "WEBP", quality=90, method=4)
    thumb = rgba.copy()
    thumb.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.LANCZOS)
    thumb.save(p["cutout_thumb"], "WEBP", quality=85, method=4)
    return fg
