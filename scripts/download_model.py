"""One-time setup: download the background-removal model into models/.

This is the only step that touches the internet. The app and worker then load
the model from disk and never download anything at runtime.
"""
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
model_dir = Path(os.environ.get("CLOSET_MODELS", BASE_DIR / "models"))
model_dir.mkdir(parents=True, exist_ok=True)
os.environ["U2NET_HOME"] = str(model_dir)
sys.path.insert(0, str(BASE_DIR))

from closet.worker import MODEL, model_file  # noqa: E402
from rembg import new_session  # noqa: E402

new_session(MODEL)
print(f"Background model ready: {model_file(model_dir)}")

# Clothing-type model: CLIP ViT-B/32, quantized ONNX export.
import urllib.request  # noqa: E402

CLIP_URL = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/"
clip_dir = model_dir / "clip"
clip_dir.mkdir(exist_ok=True)
for remote in ("onnx/vision_model_quantized.onnx", "onnx/text_model_quantized.onnx",
               "tokenizer.json"):
    target = clip_dir / Path(remote).name
    if target.exists():
        continue
    print(f"Downloading {remote} ...")
    tmp = target.with_suffix(".part")
    urllib.request.urlretrieve(CLIP_URL + remote, tmp)
    tmp.rename(target)
print(f"Type model ready: {clip_dir}")
