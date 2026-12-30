"""Clean/dirty status. Dirty pieces are skipped by the outfit rules."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import rules as R
from .db import get_db
from .items import CATEGORY_LABEL, image_url
from .profiles import pid

bp = Blueprint("laundry", __name__, url_prefix="/laundry")

# Pieces ticked by default in "which pieces go to laundry?"
DEFAULT_TO_WASH = {"base"}


def safe_next(default):
    nxt = request.values.get("next", "")
    if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt:
        return nxt
    return default


def set_status(item_ids, status):
    if not item_ids:
        return 0
    db = get_db()
    marks = ",".join("?" * len(item_ids))
    cur = db.execute(
        f"UPDATE item SET laundry = ? WHERE profile_id = ? AND id IN ({marks})",
        (status, pid(), *item_ids))
    db.commit()
    return cur.rowcount


@bp.route("/")
def index():
    rows = get_db().execute(
        "SELECT * FROM item WHERE profile_id = ? AND laundry = 'dirty' ORDER BY category, id",
        (pid(),)).fetchall()
    return render_template("laundry.html", items=rows, labels=CATEGORY_LABEL, image_url=image_url)


@bp.route("/clean", methods=["POST"])
def clean():
    ids = [int(i) for i in request.form.getlist("item") if i.isdigit()]
    if request.form.get("all") == "1":
        ids = [r["id"] for r in get_db().execute(
            "SELECT id FROM item WHERE profile_id = ? AND laundry = 'dirty'", (pid(),))]
    n = set_status(ids, "clean")
    flash(f"{n} piece{'s' if n != 1 else ''} back in the closet." if n else "Nothing changed.")
    return redirect(safe_next(url_for("laundry.index")))


@bp.route("/dirty", methods=["POST"])
def dirty():
    ids = [int(i) for i in request.form.getlist("item") if i.isdigit()]
    n = set_status(ids, "dirty")
    flash(f"{n} piece{'s' if n != 1 else ''} in the laundry." if n else "Nothing changed.")
    return redirect(safe_next(url_for("laundry.index")))


@bp.route("/after/<int:outfit_id>", methods=["GET", "POST"])
def after(outfit_id):
    """After wearing an outfit: which pieces go to the laundry?"""
    from .outfits import saved_outfit
    o = saved_outfit(outfit_id)
    if o is None:
        abort(404)
    nxt = safe_next(url_for("today.index"))
    if request.method == "POST":
        chosen = {int(i) for i in request.form.getlist("item") if i.isdigit()}
        ids = [p["id"] for p in R.pieces(o) if p["id"] in chosen]
        set_status(ids, "dirty")
        flash(f"Marked as worn. {len(ids)} piece{'s' if len(ids) != 1 else ''} to the laundry. "
              f"This outfit won't be suggested again for {R.SKIP_OUTFIT_WORN_DAYS} days.")
        return redirect(nxt)
    pieces = [(slot, o[slot]) for slot in R.SLOTS if o.get(slot) is not None]
    return render_template("laundry_after.html", pieces=pieces, default=DEFAULT_TO_WASH,
                           outfit_id=outfit_id, next=nxt, R=R, image_url=image_url)
