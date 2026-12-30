from flask import (
    Blueprint, abort, current_app, flash, jsonify, redirect, render_template,
    request, send_from_directory, session, url_for,
)

import json

from . import attributes as A
from . import images
from .db import get_db
from .profiles import pid

bp = Blueprint("items", __name__)

# key, singular label, plural label (filter chips)
CATEGORIES = [
    ("top", "Top", "Tops"),
    ("bottom", "Bottom", "Bottoms"),
    ("dress", "Dress", "Dresses"),
    ("mid", "Mid layer", "Mid layers"),
    ("outer", "Outer layer", "Outer layers"),
    ("shoes", "Shoes", "Shoes"),
    ("accessory", "Accessory", "Accessories"),
]
CATEGORY_KEYS = {c[0] for c in CATEGORIES}
CATEGORY_LABEL = {c[0]: c[1] for c in CATEGORIES}

MAX_FILES = 30


def image_url(item, size="thumb"):
    """URL of the image to show for an item: cutout when available and chosen."""
    if item["use_cutout"] and item["bg_status"] == "done":
        name = f"{item['image_id']}_t.webp" if size == "thumb" else f"{item['image_id']}.webp"
        kind = "cutouts"
    else:
        name = f"{item['image_id']}.jpg"
        kind = "thumbs" if size == "thumb" else "originals"
    return url_for("items.media", kind=kind, name=name, v=item["updated_at"])


def _get_item(item_id):
    item = get_db().execute(
        "SELECT * FROM item WHERE id = ? AND profile_id = ?", (item_id, pid())
    ).fetchone()
    if item is None:
        abort(404)
    return item


def _clip(field, limit):
    return request.form.get(field, "").strip()[:limit]


@bp.route("/")
def closet():
    current = request.args.get("c")
    if current not in CATEGORY_KEYS and current != "dirty":
        current = None
    db = get_db()
    counts = {
        row["category"]: row["n"]
        for row in db.execute(
            "SELECT category, COUNT(*) AS n FROM item WHERE profile_id = ? GROUP BY category",
            (pid(),),
        )
    }
    sql = "SELECT * FROM item WHERE profile_id = ?"
    args = [pid()]
    if current == "dirty":
        sql += " AND laundry = 'dirty'"
    elif current:
        sql += " AND category = ?"
        args.append(current)
    items = db.execute(sql + " ORDER BY id DESC", args).fetchall()
    dirty = db.execute(
        "SELECT COUNT(*) FROM item WHERE profile_id = ? AND laundry = 'dirty'", (pid(),)
    ).fetchone()[0]
    unreviewed = db.execute(
        "SELECT COUNT(*) FROM item WHERE profile_id = ? AND details_confirmed = 0", (pid(),)
    ).fetchone()[0]
    return render_template(
        "closet.html",
        unreviewed=unreviewed,
        dirty=dirty,
        items=items,
        categories=CATEGORIES,
        labels=CATEGORY_LABEL,
        current=current,
        counts=counts,
        total=sum(counts.values()),
        upload_category=(current if current in CATEGORY_KEYS else None)
        or session.get("last_category", "top"),
        max_files=MAX_FILES,
    )


@bp.route("/items/upload", methods=["POST"])
def upload():
    category = request.form.get("category")
    if category not in CATEGORY_KEYS:
        flash("Pick a category for the photos.")
        return redirect(url_for("items.closet"))
    files = [f for f in request.files.getlist("photos") if f and f.filename]
    if not files:
        flash("Choose at least one photo.")
        return redirect(url_for("items.closet", c=category))
    if len(files) > MAX_FILES:
        flash(f"Up to {MAX_FILES} photos at a time, please.")
        return redirect(url_for("items.closet", c=category))

    db = get_db()
    added, skipped = 0, []
    for f in files:
        try:
            image_id, width, height = images.ingest(f.stream, current_app.config["MEDIA_DIR"])
        except images.BadImage:
            skipped.append(f.filename[:60])
            continue
        layers = A.DEFAULT_LAYERS.get(category, set())
        db.execute(
            "INSERT INTO item (profile_id, category, image_id, width, height, "
            "wear_base, wear_mid, wear_outer) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pid(), category, image_id, width, height,
             int("base" in layers), int("mid" in layers), int("outer" in layers)),
        )
        db.commit()
        added += 1

    session["last_category"] = category
    if added:
        flash(f"Added {added} item{'s' if added != 1 else ''}. Backgrounds, colors and types "
              "are being worked out; tap Review details when they're ready.")
    if skipped:
        flash("Couldn't read: " + ", ".join(skipped))
    return redirect(url_for("items.closet", c=category))


def suggestions(item):
    """Detected/suggested values for an item, used to preselect the edit form."""
    types = json.loads(item["type_suggestions"]) if item["type_suggestions"] else None
    by_cat = {cat: v[0] for cat, v in (types or {}).get("by_category", {}).items()}
    best = (types or {}).get("best")
    return {"types": by_cat, "best": best, "color": item["color_suggested"]}


def chosen(item):
    """Current values to show: confirmed values, else suggestions, else defaults."""
    sug = suggestions(item)
    type_by_cat = dict(sug["types"])
    if item["type"]:
        type_by_cat[item["category"]] = item["type"]
    t = type_by_cat.get(item["category"], "")
    defaults = A.TYPE_DEFAULTS.get(t, (0, 0))
    return {
        "type_by_cat": type_by_cat,
        "color": item["color"] if item["color"] in A.COLOR_KEYS else sug["color"],
        "pattern": item["pattern"] or "solid",
        "formality": item["formality"] or defaults[0],
        "warmth": item["warmth"] or defaults[1],
        "layers": {k for k, col in (("base", "wear_base"), ("mid", "wear_mid"),
                                     ("outer", "wear_outer")) if item[col]},
    }


def _int_choice(field, valid):
    v = request.form.get(field, "")
    return int(v) if v.isdigit() and int(v) in valid else 0


def next_unreviewed(after_id=None):
    sql = "SELECT id FROM item WHERE profile_id = ? AND details_confirmed = 0"
    args = [pid()]
    if after_id is not None:
        sql += " AND id != ?"
        args.append(after_id)
    row = get_db().execute(sql + " ORDER BY id LIMIT 1", args).fetchone()
    return row["id"] if row else None


@bp.route("/items/review")
def review():
    item_id = next_unreviewed()
    if item_id is None:
        flash("Every item has its details set.")
        return redirect(url_for("items.closet"))
    return redirect(url_for("items.edit", item_id=item_id))


@bp.route("/items/<int:item_id>", methods=["GET", "POST"])
def edit(item_id):
    item = _get_item(item_id)
    if request.method == "POST":
        f = request.form
        category = f.get("category")
        if category not in CATEGORY_KEYS:
            flash("Pick a category.")
            return redirect(url_for("items.edit", item_id=item_id))
        type_ = f.get(f"type_{category}", "")
        if type_ not in A.TYPE_NAMES[category]:
            type_ = ""
        color = f.get("color", "")
        if color not in A.COLOR_KEYS:
            color = ""
        pattern = f.get("pattern", "")
        if pattern not in A.PATTERN_KEYS:
            pattern = ""
        layers = set(f.getlist("layer")) & {k for k, _ in A.LAYERS}
        if category in A.LAYERABLE:
            if not layers:
                flash("Pick at least one place this can be worn: base, middle or outer.")
                return redirect(url_for("items.edit", item_id=item_id))
        else:
            layers = set()
        db = get_db()
        db.execute(
            "UPDATE item SET category = ?, type = ?, name = ?, color = ?, pattern = ?, "
            "formality = ?, warmth = ?, wear_base = ?, wear_mid = ?, wear_outer = ?, "
            "notes = ?, use_cutout = ?, details_confirmed = 1, updated_at = datetime('now') "
            "WHERE id = ?",
            (
                category, type_, _clip("name", 80), color, pattern,
                _int_choice("formality", A.FORMALITY_LABEL),
                _int_choice("warmth", A.WARMTH_LABEL),
                int("base" in layers), int("mid" in layers), int("outer" in layers),
                _clip("notes", 500),
                1 if f.get("use_cutout") == "1" else 0,
                item_id,
            ),
        )
        db.commit()
        if f.get("then") == "next":
            nxt = next_unreviewed(after_id=item_id)
            if nxt is not None:
                flash("Saved. Here's the next one.")
                return redirect(url_for("items.edit", item_id=nxt))
            flash("Saved. That was the last item to review.")
        else:
            flash("Saved.")
        return redirect(url_for("items.closet", c=category))
    return render_template(
        "item_edit.html", item=item, categories=CATEGORIES, A=A,
        cur=chosen(item), sug=suggestions(item),
        more_to_review=next_unreviewed(after_id=item_id) is not None,
    )


@bp.route("/palette.css")
def palette_css():
    css = "".join(".sw-%s{background:rgb%s}" % (k, rgb) for k, _, rgb in A.COLORS)
    resp = current_app.response_class(css, mimetype="text/css")
    resp.cache_control.max_age = 3600
    return resp


@bp.route("/items/<int:item_id>/laundry", methods=["POST"])
def toggle_laundry(item_id):
    item = _get_item(item_id)
    new = "clean" if item["laundry"] == "dirty" else "dirty"
    db = get_db()
    db.execute("UPDATE item SET laundry = ? WHERE id = ?", (new, item_id))
    db.commit()
    flash("Back in the closet." if new == "clean" else "In the laundry: it won't be suggested until it's clean.")
    return redirect(url_for("items.edit", item_id=item_id))


@bp.route("/items/<int:item_id>/retry", methods=["POST"])
def retry(item_id):
    item = _get_item(item_id)
    images.remove_files(current_app.config["MEDIA_DIR"], item["image_id"], cutouts_only=True)
    db = get_db()
    db.execute(
        "UPDATE item SET bg_status = 'pending', bg_error = NULL, analysis_status = 'pending', "
        "updated_at = datetime('now') WHERE id = ?",
        (item_id,),
    )
    db.commit()
    flash("Background removal queued again.")
    return redirect(url_for("items.edit", item_id=item_id))


@bp.route("/items/<int:item_id>/delete", methods=["GET", "POST"])
def delete(item_id):
    item = _get_item(item_id)
    if request.method == "POST":
        db = get_db()
        db.execute("DELETE FROM item WHERE id = ?", (item_id,))
        db.commit()
        images.remove_files(current_app.config["MEDIA_DIR"], item["image_id"])
        flash("Item deleted.")
        return redirect(url_for("items.closet", c=item["category"]))
    return render_template("item_delete.html", item=item, labels=CATEGORY_LABEL)


@bp.route("/items/status")
def status():
    ids = []
    for part in request.args.get("ids", "").split(",")[:200]:
        if part.isdigit():
            ids.append(int(part))
    if not ids:
        return jsonify(items=[])
    marks = ",".join("?" * len(ids))
    rows = get_db().execute(
        f"SELECT * FROM item WHERE profile_id = ? AND id IN ({marks})", [pid(), *ids]
    ).fetchall()
    return jsonify(items=[
        {"id": r["id"], "status": r["bg_status"], "thumb": image_url(r), "error": r["bg_error"]}
        for r in rows
    ])


@bp.route("/media/<kind>/<name>")
def media(kind, name):
    if kind not in images.MEDIA_SUBDIRS or not images.MEDIA_NAME_RE.match(name):
        abort(404)
    # URLs carry ?v=<updated_at>, so a long cache lifetime is safe.
    return send_from_directory(
        current_app.config["MEDIA_DIR"] / kind, name, max_age=30 * 24 * 3600
    )
