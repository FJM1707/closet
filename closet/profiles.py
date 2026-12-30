"""Profiles: each person has their own closet, body photo, outfits and style notes.

Profiles share the one household login; they keep closets apart, they are not
a security boundary between people.
"""
from flask import (
    Blueprint, abort, current_app, flash, g, redirect, render_template, request,
    session, url_for,
)

from . import attributes as A
from . import images
from .db import get_db

bp = Blueprint("profiles", __name__, url_prefix="/profiles")

MAX_PROFILES = 12


def pid():
    """The current profile's id (falls back to the first profile)."""
    if "profile_id" not in g:
        db = get_db()
        want = session.get("profile_id")
        row = None
        if want is not None:
            row = db.execute("SELECT id FROM profile WHERE id = ?", (want,)).fetchone()
        if row is None:
            row = db.execute("SELECT id FROM profile ORDER BY id LIMIT 1").fetchone()
            session["profile_id"] = row["id"]
        g.profile_id = row["id"]
    return g.profile_id


def current():
    return get_db().execute("SELECT * FROM profile WHERE id = ?", (pid(),)).fetchone()


def parse_colors(text):
    return [c for c in (text or "").split(",") if c in A.COLOR_KEYS]


def style_notes(profile_id=None):
    """Style notes in the form rules.py expects."""
    row = get_db().execute(
        "SELECT favorite_colors, avoid_colors, preferred_formality FROM profile WHERE id = ?",
        (profile_id or pid(),)).fetchone()
    return {
        "favorite": parse_colors(row["favorite_colors"]),
        "avoid": parse_colors(row["avoid_colors"]),
        "formality": row["preferred_formality"] or 0,
    }


def switch_to(profile_id):
    session["profile_id"] = profile_id
    session.pop("draft", None)  # outfit suggestions belong to one person
    session.pop("today", None)
    session.pop("plan_day", None)
    session.pop("last_category", None)
    g.pop("profile_id", None)


def profile_count():
    return get_db().execute("SELECT COUNT(*) FROM profile").fetchone()[0]


def character():
    """What the sidebar shows for the current person: their body photo, if any."""
    from .body import body_url, get_body
    body = get_body()
    if body is None:
        return None
    return {"src": body_url(body, "thumb"), "cutout": body["bg_status"] == "done" and body["use_cutout"]}


def nav_context():
    if not session.get("authed"):
        return {}
    try:
        prof = current()
        return {"current_profile": prof, "profile_total": profile_count(),
                "character": character(), "favorite_colors": parse_colors(prof["favorite_colors"])}
    except Exception:  # e.g. during a restore
        return {}


def _get(profile_id):
    row = get_db().execute("SELECT * FROM profile WHERE id = ?", (profile_id,)).fetchone()
    if row is None:
        abort(404)
    return row


# ------------------------------------------------------------------ routes

@bp.route("/")
def choose():
    rows = get_db().execute(
        "SELECT p.*, (SELECT COUNT(*) FROM item i WHERE i.profile_id = p.id) AS items "
        "FROM profile p ORDER BY p.id").fetchall()
    return render_template("profiles.html", profiles=rows, current_id=pid(),
                           can_add=len(rows) < MAX_PROFILES)


@bp.route("/<int:profile_id>/use", methods=["POST"])
def use(profile_id):
    row = _get(profile_id)
    switch_to(row["id"])
    flash(f"Now using {row['name']}'s closet.")
    return redirect(url_for("today.index"))


@bp.route("/new", methods=["GET", "POST"])
def new():
    if profile_count() >= MAX_PROFILES:
        flash(f"Up to {MAX_PROFILES} profiles.")
        return redirect(url_for("profiles.choose"))
    if request.method == "POST":
        values, error = _read_form()
        if error:
            flash(error)
            return render_template("profile_edit.html", profile=None, form=request.form, A=A)
        db = get_db()
        cur = db.execute(
            "INSERT INTO profile (name, favorite_colors, avoid_colors, preferred_formality) "
            "VALUES (?, ?, ?, ?)", values)
        db.commit()
        switch_to(cur.lastrowid)
        flash(f"Profile {values[0]} created. Add their clothes here.")
        return redirect(url_for("items.closet"))
    return render_template("profile_edit.html", profile=None, form=None, A=A)


@bp.route("/<int:profile_id>/edit", methods=["GET", "POST"])
def edit(profile_id):
    row = _get(profile_id)
    if request.method == "POST":
        values, error = _read_form()
        if error:
            flash(error)
            return render_template("profile_edit.html", profile=row, form=request.form, A=A)
        db = get_db()
        db.execute(
            "UPDATE profile SET name = ?, favorite_colors = ?, avoid_colors = ?, "
            "preferred_formality = ? WHERE id = ?", (*values, profile_id))
        db.commit()
        session.pop("draft", None)  # suggestions may change with new notes
        flash("Profile saved.")
        return redirect(url_for("profiles.choose"))
    return render_template("profile_edit.html", profile=row, form=None, A=A)


def _read_form():
    f = request.form
    name = f.get("name", "").strip()[:40]
    if not name:
        return None, "Give the profile a name."
    fav = [c for c in f.getlist("favorite") if c in A.COLOR_KEYS]
    avoid = [c for c in f.getlist("avoid") if c in A.COLOR_KEYS]
    both = set(fav) & set(avoid)
    if both:
        names = ", ".join(A.COLOR_LABEL[c] for c in sorted(both))
        return None, f"{names} can't be both a favorite and a color to avoid."
    pref = f.get("formality", "0")
    pref = int(pref) if pref.isdigit() and int(pref) in A.FORMALITY_LABEL else 0
    return (name, ",".join(fav), ",".join(avoid), pref), None


@bp.route("/<int:profile_id>/delete", methods=["GET", "POST"])
def delete(profile_id):
    row = _get(profile_id)
    db = get_db()
    if profile_count() <= 1:
        flash("You can't delete the only profile.")
        return redirect(url_for("profiles.choose"))
    counts = {
        "items": db.execute("SELECT COUNT(*) FROM item WHERE profile_id = ?", (profile_id,)).fetchone()[0],
        "outfits": db.execute("SELECT COUNT(*) FROM outfit WHERE profile_id = ?", (profile_id,)).fetchone()[0],
    }
    if request.method == "GET":
        return render_template("profile_delete.html", profile=row, counts=counts)
    if request.form.get("confirm") != "yes":
        flash("Tick the box to confirm.")
        return redirect(url_for("profiles.delete", profile_id=profile_id))

    from .backup import BackupError, create_backup
    c = current_app.config
    try:
        safety = create_backup(c["DB_PATH"], c["MEDIA_DIR"], c["BACKUP_DIR"], suffix="-pre-delete")
    except BackupError as e:
        flash(f"Not deleted: couldn't make a safety backup first ({e}).")
        return redirect(url_for("profiles.choose"))

    image_ids = [r["image_id"] for r in db.execute(
        "SELECT image_id FROM item WHERE profile_id = ? "
        "UNION ALL SELECT image_id FROM body_photo WHERE profile_id = ?", (profile_id, profile_id))]
    for table in ("wear_log", "rating", "never_pair", "plan"):
        db.execute(f"DELETE FROM {table} WHERE profile_id = ?", (profile_id,))
    db.execute("DELETE FROM outfit WHERE profile_id = ?", (profile_id,))
    db.execute("DELETE FROM item WHERE profile_id = ?", (profile_id,))
    db.execute("DELETE FROM body_photo WHERE profile_id = ?", (profile_id,))
    db.execute("DELETE FROM profile WHERE id = ?", (profile_id,))
    db.commit()
    for image_id in image_ids:
        images.remove_files(c["MEDIA_DIR"], image_id)
    if session.get("profile_id") == profile_id:
        switch_to(db.execute("SELECT id FROM profile ORDER BY id LIMIT 1").fetchone()["id"])
    flash(f"Deleted {row['name']}'s profile. A backup from just before is saved as {safety.name}.")
    return redirect(url_for("profiles.choose"))
