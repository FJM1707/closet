"""Calendar of planned and worn outfits."""
import calendar
from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from . import rules as R
from .db import get_db
from .profiles import pid

bp = Blueprint("planner", __name__, url_prefix="/calendar")


def parse_day(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        abort(404)


def set_plan(day, outfit_id):
    db = get_db()
    db.execute("INSERT INTO plan (profile_id, day, outfit_id) VALUES (?, ?, ?) "
               "ON CONFLICT (profile_id, day) DO UPDATE SET outfit_id = excluded.outfit_id",
               (pid(), day.isoformat(), outfit_id))
    db.commit()


def planned_for(day):
    row = get_db().execute("SELECT outfit_id FROM plan WHERE profile_id = ? AND day = ?",
                           (pid(), day.isoformat())).fetchone()
    return row["outfit_id"] if row else None


def worn_on(day):
    """[(outfit_id or None, {slot-less list of items})] worn that day."""
    db = get_db()
    events = {}
    for r in db.execute(
            "SELECT w.event_id, w.outfit_id, i.* FROM wear_log w JOIN item i ON i.id = w.item_id "
            "WHERE w.profile_id = ? AND w.worn_on = ? ORDER BY w.id", (pid(), day.isoformat())):
        events.setdefault(r["event_id"], (r["outfit_id"], []))[1].append(r)
    return list(events.values())


def _outfit_preview(oid):
    from .outfits import _body_for_render, preview_url, saved_outfit
    o = saved_outfit(oid)
    if o is None or o["base"] is None:
        return None, None
    return o, preview_url(o, True, _body_for_render())


@bp.route("/")
def month():
    today = date.today()
    m = request.args.get("m", "")
    try:
        first = date.fromisoformat(m + "-01") if m else today.replace(day=1)
    except ValueError:
        first = today.replace(day=1)
    weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(first.year, first.month)
    start, end = weeks[0][0].isoformat(), weeks[-1][-1].isoformat()
    db = get_db()
    plans = {r["day"]: r["outfit_id"] for r in db.execute(
        "SELECT day, outfit_id FROM plan WHERE profile_id = ? AND day BETWEEN ? AND ?",
        (pid(), start, end))}
    worn = {r["worn_on"] for r in db.execute(
        "SELECT DISTINCT worn_on FROM wear_log WHERE profile_id = ? AND worn_on BETWEEN ? AND ?",
        (pid(), start, end))}
    prev_m = (first - timedelta(days=1)).strftime("%Y-%m")
    next_m = (first + timedelta(days=32)).strftime("%Y-%m")
    previews = {}
    for day_s, oid in plans.items():
        _, url = _outfit_preview(oid)
        previews[day_s] = url
    return render_template("calendar.html", weeks=weeks, first=first, today=today,
                           plans=plans, worn=worn, previews=previews, prev_m=prev_m, next_m=next_m)


@bp.route("/<day>")
def day(day):
    d = parse_day(day)
    oid = planned_for(d)
    planned, planned_img = _outfit_preview(oid) if oid else (None, None)
    from .outfits import _body_for_render, preview_url
    body = _body_for_render()
    worn = []
    for worn_oid, items in worn_on(d):
        img = None
        if worn_oid:
            _, img = _outfit_preview(worn_oid)
        worn.append({"outfit_id": worn_oid, "items": items, "img": img})
    saved = get_db().execute(
        "SELECT o.id, o.reason, o.occasion, o.weather FROM outfit o WHERE o.profile_id = ? "
        "ORDER BY o.id DESC LIMIT 30", (pid(),)).fetchall()
    saved_cards = []
    for s in saved:
        o, img = _outfit_preview(s["id"])
        if o is not None:
            saved_cards.append({"row": s, "img": img})
    return render_template("calendar_day.html", day=d, today=date.today(), planned=planned,
                           planned_id=oid, planned_img=planned_img, worn=worn,
                           saved=saved_cards, R=R)


@bp.route("/<day>/plan", methods=["POST"])
def plan(day):
    d = parse_day(day)
    oid = request.form.get("outfit_id", "")
    if not oid.isdigit() or not get_db().execute(
            "SELECT 1 FROM outfit WHERE id = ? AND profile_id = ?", (int(oid), pid())).fetchone():
        abort(404)
    set_plan(d, int(oid))
    flash(f"Planned for {d.strftime('%A, %b %-d')}.")
    return redirect(url_for("planner.day", day=day))


@bp.route("/<day>/unplan", methods=["POST"])
def unplan(day):
    d = parse_day(day)
    db = get_db()
    db.execute("DELETE FROM plan WHERE profile_id = ? AND day = ?", (pid(), d.isoformat()))
    db.commit()
    flash("Plan removed.")
    return redirect(url_for("planner.day", day=day))


@bp.route("/<day>/suggest", methods=["POST"])
def suggest_for(day):
    """Go to the Outfits screen to pick a suggestion for this day."""
    d = parse_day(day)
    session["plan_day"] = d.isoformat()
    flash(f"Pick an occasion and weather, then tap “Plan for {d.strftime('%a %b %-d')}” on an outfit.")
    return redirect(url_for("outfits.index"))
