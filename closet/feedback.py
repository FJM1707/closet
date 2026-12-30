"""Thumbs up/down on outfits and the never-pair list. rules.py uses both."""
from flask import Blueprint, flash, redirect, render_template, request, url_for

from .db import get_db
from .items import CATEGORY_LABEL, image_url
from .laundry import safe_next
from .profiles import pid

bp = Blueprint("feedback", __name__)


def _own_ids(raw):
    ids = {int(x) for x in raw.split(",") if x.strip().isdigit()}
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    return sorted(r["id"] for r in get_db().execute(
        f"SELECT id FROM item WHERE profile_id = ? AND id IN ({marks})", (pid(), *ids)))


@bp.route("/rate", methods=["POST"])
def rate():
    ids = _own_ids(request.form.get("ids", ""))
    value = request.form.get("value")
    nxt = safe_next(url_for("outfits.index"))
    if len(ids) < 2 or value not in ("1", "-1", "0"):
        flash("Couldn't save that rating.")
        return redirect(nxt)
    from .outfits import items_key
    key = items_key(ids)
    db = get_db()
    if value == "0":
        db.execute("DELETE FROM rating WHERE profile_id = ? AND items_key = ?", (pid(), key))
        flash("Rating cleared.")
    else:
        db.execute(
            "INSERT INTO rating (profile_id, items_key, value) VALUES (?, ?, ?) "
            "ON CONFLICT (profile_id, items_key) DO UPDATE SET value = excluded.value, "
            "created_at = datetime('now')", (pid(), key, int(value)))
        flash("Thumbs up. Outfits like this will come up more." if value == "1"
              else "Thumbs down. This outfit won't be suggested again.")
    db.commit()
    return redirect(nxt)


@bp.route("/never-pair/")
def never_list():
    db = get_db()
    rows = db.execute(
        "SELECT n.item_a, n.item_b FROM never_pair n WHERE n.profile_id = ? ORDER BY n.created_at DESC",
        (pid(),)).fetchall()
    items = {r["id"]: r for r in db.execute("SELECT * FROM item WHERE profile_id = ?", (pid(),))}
    pairs = [(items[r["item_a"]], items[r["item_b"]]) for r in rows
             if r["item_a"] in items and r["item_b"] in items]
    return render_template("never_pair.html", pairs=pairs, labels=CATEGORY_LABEL, image_url=image_url)


@bp.route("/never-pair/new", methods=["GET", "POST"])
def never_new():
    nxt = safe_next(url_for("feedback.never_list"))
    if request.method == "POST":
        ids = _own_ids(",".join(request.form.getlist("item")))
        if len(ids) != 2:
            flash("Pick exactly two pieces.")
            return redirect(url_for("feedback.never_new", ids=request.form.get("ids", ""), next=nxt))
        db = get_db()
        db.execute("INSERT OR IGNORE INTO never_pair (profile_id, item_a, item_b) VALUES (?, ?, ?)",
                   (pid(), ids[0], ids[1]))
        db.commit()
        flash("Those two won't be put together again.")
        return redirect(nxt)
    ids = _own_ids(request.args.get("ids", ""))
    if not ids:  # no outfit given: choose from the whole closet
        ids = [r["id"] for r in get_db().execute(
            "SELECT id FROM item WHERE profile_id = ? ORDER BY category, id", (pid(),))]
    marks = ",".join("?" * len(ids)) or "NULL"
    items = get_db().execute(f"SELECT * FROM item WHERE id IN ({marks}) ORDER BY category, id",
                             ids).fetchall()
    return render_template("never_pair_new.html", items=items, labels=CATEGORY_LABEL,
                           image_url=image_url, next=nxt, ids=request.args.get("ids", ""))


@bp.route("/never-pair/remove", methods=["POST"])
def never_remove():
    ids = _own_ids(f"{request.form.get('a', '')},{request.form.get('b', '')}")
    if len(ids) == 2:
        db = get_db()
        db.execute("DELETE FROM never_pair WHERE profile_id = ? AND item_a = ? AND item_b = ?",
                   (pid(), ids[0], ids[1]))
        db.commit()
        flash("Removed from the never-pair list.")
    return redirect(url_for("feedback.never_list"))
