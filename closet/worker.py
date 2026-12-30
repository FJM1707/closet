"""Background-removal worker. Run with: .venv/bin/python -m closet.worker

Runs as its own process so a slow or crashing model can't take down the web
server. Items wait in the database with bg_status = 'pending'.
"""
import gc
import json
import logging
import os
import signal
import time

from . import analyze, images
from .db import connect

log = logging.getLogger("closet.worker")

MODEL = "isnet-general-use"
POLL_SECONDS = 3
UNLOAD_AFTER_IDLE = 300  # free the model's memory when idle (matters on the Pi)

# (table, crop). Body photos go first: someone is waiting to set points on it.
# Body cutouts keep the full frame so marked points stay aligned.
QUEUES = (("body_photo", False), ("item", True))


def model_file(model_dir):
    return model_dir / "models" / MODEL / f"{MODEL}.onnx"


class Remover:
    """Loads the rembg model on first use, from local disk only."""

    def __init__(self, model_dir):
        self.model_dir = model_dir
        self.session = None
        self._remove = None
        self.last_used = 0.0

    def __call__(self, img):
        if self.session is None:
            if not model_file(self.model_dir).exists():
                raise images.CutoutFailed(
                    "Background model not installed (run scripts/download_model.py)."
                )
            os.environ["U2NET_HOME"] = str(self.model_dir)
            import onnxruntime as ort
            from rembg import new_session, remove

            opts = ort.SessionOptions()
            # The memory arena roughly doubles RAM use for no speed gain here.
            opts.enable_cpu_mem_arena = False
            opts.intra_op_num_threads = int(os.environ.get("CLOSET_BG_THREADS", "2"))
            opts.inter_op_num_threads = 1
            log.info("Loading background-removal model")
            self.session = new_session(MODEL, sess_opts=opts)
            self._remove = remove
        self.last_used = time.monotonic()
        return self._remove(img, session=self.session, post_process_mask=True)

    def unload_if_idle(self):
        if self.session is not None and time.monotonic() - self.last_used > UNLOAD_AFTER_IDLE:
            log.info("Unloading idle model")
            self.session = None
            self._remove = None
            gc.collect()


def reset_stuck(db_path):
    conn = connect(db_path)
    try:
        for table, _ in QUEUES:
            conn.execute(f"UPDATE {table} SET bg_status = 'pending' WHERE bg_status = 'processing'")
        conn.execute(
            "UPDATE item SET analysis_status = 'pending' WHERE analysis_status = 'processing'"
        )
        conn.commit()
    finally:
        conn.close()


def process_one(db_path, media_dir, remove_fn):
    """Process the next pending image. Returns False when there was nothing to do."""
    conn = connect(db_path)
    try:
        for table, crop in QUEUES:
            row = conn.execute(
                f"UPDATE {table} SET bg_status = 'processing', bg_error = NULL "
                f"WHERE id = (SELECT id FROM {table} WHERE bg_status = 'pending' "
                "ORDER BY id LIMIT 1) RETURNING id, image_id"
            ).fetchone()
            conn.commit()
            if row is not None:
                break
        else:
            return False

        item_id, image_id = row["id"], row["image_id"]
        try:
            fg = images.make_cutout(media_dir, image_id, remove_fn, crop=crop)
            status, error = "done", None
            log.info("%s %s: cutout done (%.0f%% foreground)", table, item_id, fg * 100)
        except images.CutoutFailed as e:
            status, error = "failed", str(e)
            log.info("%s %s: kept original: %s", table, item_id, e)
        except Exception as e:  # model or decode error: keep the original
            status, error = "failed", f"Background removal error ({type(e).__name__})."
            log.exception("%s %s: background removal crashed", table, item_id)

        if status == "failed":
            images.remove_files(media_dir, image_id, cutouts_only=True)

        cur = conn.execute(
            f"UPDATE {table} SET bg_status = ?, bg_error = ?, updated_at = datetime('now') "
            "WHERE id = ? AND image_id = ? AND bg_status = 'processing'",
            (status, error, item_id, image_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            # Item was deleted, retried or replaced by a restore while we worked.
            images.remove_files(media_dir, image_id, cutouts_only=True)
        return True
    finally:
        conn.close()


def analyze_one(db_path, media_dir, classifier):
    """Detect color and suggest a type for the next item whose cutout is settled."""
    conn = connect(db_path)
    try:
        row = conn.execute(
            "UPDATE item SET analysis_status = 'processing' WHERE id = ("
            "SELECT id FROM item WHERE analysis_status = 'pending' "
            "AND bg_status IN ('done', 'failed') ORDER BY id LIMIT 1) "
            "RETURNING id, image_id, bg_status"
        ).fetchone()
        conn.commit()
        if row is None:
            return False
        try:
            color, hexval, types = analyze.analyze_item(
                media_dir, row["image_id"], row["bg_status"] == "done", classifier)
            status = "done"
        except Exception:
            log.exception("item %s: analysis failed", row["id"])
            color, hexval, types, status = "", "", None, "failed"
        conn.execute(
            "UPDATE item SET analysis_status = ?, color_suggested = ?, color_hex = ?, "
            "type_suggestions = ? WHERE id = ? AND image_id = ? AND analysis_status = 'processing'",
            (status, color, hexval, json.dumps(types) if types else None,
             row["id"], row["image_id"]),
        )
        conn.commit()
        log.info("item %s: color %s, type %s", row["id"], color,
                 types["best"] if types else "(no type model)")
        return True
    finally:
        conn.close()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s worker %(levelname)s %(message)s")
    from . import create_app

    app = create_app()  # runs migrations, validates config
    db_path, media_dir = app.config["DB_PATH"], app.config["MEDIA_DIR"]
    remover = Remover(app.config["MODEL_DIR"])
    classifier = analyze.TypeClassifier(app.config["MODEL_DIR"] / "clip")
    if not classifier.available():
        log.warning("Type model not installed; only colors will be detected "
                    "(run scripts/download_model.py)")
    reset_stuck(db_path)

    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    last_work = time.monotonic()
    log.info("Worker started")
    while not stopping:
        try:
            worked = process_one(db_path, media_dir, remover) or \
                analyze_one(db_path, media_dir, classifier)
        except Exception:
            log.exception("Worker loop error")
            worked = False
        if worked:
            last_work = time.monotonic()
        else:
            remover.unload_if_idle()
            if classifier.vision is not None and time.monotonic() - last_work > UNLOAD_AFTER_IDLE:
                classifier.unload()
                gc.collect()
            time.sleep(POLL_SECONDS)
    log.info("Worker stopped")


if __name__ == "__main__":
    main()
