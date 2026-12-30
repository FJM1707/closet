"""Body photo (for the dress-up board), body points, and the board itself."""
import json

from flask import (
    Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for,
)

from . import images
from .db import get_db
from .items import CATEGORIES, PROFILE_ID, image_url
from .render import FIT

bp = Blueprint("body", __name__)

# Points are tapped in pairs; the server sorts each pair left/right by x.
PAIRS = ("shoulder", "hip", "ankle")


def get_body():
    return get_db().execute(
        "SELECT * FROM body_photo WHERE profile_id = ?", (PROFILE_ID,)
    ).fetchone()


def body_url(body, size="full"):
    if body["use_cutout"] and body["bg_status"] == "done":
        name = f"{body['image_id']}_t.webp" if size == "thumb" else f"{body['image_id']}.webp"
        kind = "cutouts"
    else:
        name = f"{body['image_id']}.jpg"
        kind = "thumbs" if size == "thumb" else "originals"
    return url_for("items.media", kind=kind, name=name, v=body["updated_at"])


def parse_landmarks(form):
    """Read p0_x..p5_y (shoulder, shoulder, hip, hip, ankle, ankle) from a form.

    Returns (landmarks dict, None) or (None, error message).
    """
    pts = []
    for i in range(6):
        try:
            x = float(form.get(f"p{i}_x", ""))
            y = float(form.get(f"p{i}_y", ""))
        except ValueError:
            return None, "Tap all six points before saving."
        if not (0 <= x <= 1 and 0 <= y <= 1):
            return None, "A point is outside the photo."
        pts.append((round(x, 4), round(y, 4)))

    lm = {}
    for n, name in enumerate(PAIRS):
        a, b = sorted(pts[2 * n: 2 * n + 2])  # smaller x is the left side of the photo
        lm[f"{name}_l"], lm[f"{name}_r"] = list(a), list(b)

    def mid_y(name):
        return (lm[f"{name}_l"][1] + lm[f"{name}_r"][1]) / 2

    if not (mid_y("shoulder") < mid_y("hip") < mid_y("ankle")):
        return None, "Points should go shoulders, then hips, then ankles, top to bottom."
    for name in ("shoulder", "hip"):
        if lm[f"{name}_r"][0] - lm[f"{name}_l"][0] < 0.02:
            return None, f"The two {name} points are too close together."
    return lm, None


def _remove_body(body):
    images.remove_files(current_app.config["MEDIA_DIR"], body["image_id"])
    db = get_db()
    db.execute("DELETE FROM body_photo WHERE id = ?", (body["id"],))
    db.commit()


@bp.route("/me")
def me():
    body = get_body()
    return render_template(
        "me.html", body=body, body_src=body_url(body) if body else None,
        has_points=bool(body and body["landmarks"]),
    )


@bp.route("/me/upload", methods=["POST"])
def upload():
    f = request.files.get("photo")
    if not f or not f.filename:
        flash("Choose a photo first.")
        return redirect(url_for("body.me"))
    try:
        image_id, width, height = images.ingest(f.stream, current_app.config["MEDIA_DIR"])
    except images.BadImage:
        flash("That file isn't a photo I can read.")
        return redirect(url_for("body.me"))
    old = get_body()
    if old:
        _remove_body(old)
    db = get_db()
    db.execute(
        "INSERT INTO body_photo (profile_id, image_id, width, height) VALUES (?, ?, ?, ?)",
        (PROFILE_ID, image_id, width, height),
    )
    db.commit()
    flash("Photo saved. The background is being removed. Next, mark your body points.")
    return redirect(url_for("body.points"))


@bp.route("/me/points", methods=["GET", "POST"])
def points():
    body = get_body()
    if body is None:
        flash("Add a photo of yourself first.")
        return redirect(url_for("body.me"))
    if request.method == "POST":
        lm, error = parse_landmarks(request.form)
        if error:
            flash(error)
            return redirect(url_for("body.points"))
        db = get_db()
        db.execute(
            "UPDATE body_photo SET landmarks = ?, updated_at = datetime('now') WHERE id = ?",
            (json.dumps(lm), body["id"]),
        )
        db.commit()
        flash("Body points saved.")
        return redirect(url_for("body.dress"))
    # Mark points on the original: it always has the same frame as the cutout.
    original = url_for("items.media", kind="originals", name=f"{body['image_id']}.jpg",
                       v=body["updated_at"])
    return render_template(
        "points.html", body=body, src=original,
        existing=json.loads(body["landmarks"]) if body["landmarks"] else None,
    )


@bp.route("/me/options", methods=["POST"])
def options():
    body = get_body()
    if body:
        db = get_db()
        db.execute(
            "UPDATE body_photo SET use_cutout = ?, updated_at = datetime('now') WHERE id = ?",
            (1 if request.form.get("use_cutout") == "1" else 0, body["id"]),
        )
        db.commit()
        flash("Saved.")
    return redirect(url_for("body.me"))


@bp.route("/me/retry", methods=["POST"])
def retry():
    body = get_body()
    if body:
        images.remove_files(current_app.config["MEDIA_DIR"], body["image_id"], cutouts_only=True)
        db = get_db()
        db.execute(
            "UPDATE body_photo SET bg_status = 'pending', bg_error = NULL, "
            "updated_at = datetime('now') WHERE id = ?",
            (body["id"],),
        )
        db.commit()
        flash("Background removal queued again.")
    return redirect(url_for("body.me"))


@bp.route("/me/delete", methods=["GET", "POST"])
def delete():
    body = get_body()
    if body is None:
        return redirect(url_for("body.me"))
    if request.method == "POST":
        _remove_body(body)
        flash("Your photo was deleted. It stays in any backup made earlier.")
        return redirect(url_for("body.me"))
    return render_template("me_delete.html", body_thumb=body_url(body, "thumb"))


@bp.route("/me/status")
def status():
    body = get_body()
    return jsonify(status=body["bg_status"] if body else None)


@bp.route("/dress")
def dress():
    body = get_body()
    if body is None:
        flash("Add a full-length photo of yourself to use the dress-up board.")
        return redirect(url_for("body.me"))
    if not body["landmarks"]:
        flash("Mark your shoulders, hips and ankles first.")
        return redirect(url_for("body.points"))

    items = get_db().execute(
        "SELECT * FROM item WHERE profile_id = ? ORDER BY id DESC", (PROFILE_ID,)
    ).fetchall()
    board = {
        "body": {
            "image_id": body["image_id"],
            "src": body_url(body),
            "width": body["width"],
            "height": body["height"],
            "landmarks": json.loads(body["landmarks"]),
        },
        "fit": FIT,
        "items": [
            {"id": it["id"], "category": it["category"], "src": image_url(it, "full")}
            for it in items
        ],
    }
    present = {it["category"] for it in items}
    return render_template(
        "dress.html", board=board, items=items,
        categories=[c for c in CATEGORIES if c[0] in present],
        body_pending=body["bg_status"] in ("pending", "processing"),
    )
