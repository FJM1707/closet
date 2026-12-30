"""Today: one suggested outfit for the current person, for today's weather."""
import random
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from . import rules as R
from .db import get_db
from .items import image_url
from .profiles import pid

bp = Blueprint("today", __name__, url_prefix="/today")

MAX_SKIPS = 40


def get_weather(day):
    row = get_db().execute("SELECT weather, rain FROM day_weather WHERE day = ?",
                           (day.isoformat(),)).fetchone()
    return {"weather": row["weather"], "rain": bool(row["rain"])} if row else None


def state():
    today = date.today().isoformat()
    s = session.get("today")
    if not s or s.get("profile_id") != pid() or s.get("day") != today:
        s = {"profile_id": pid(), "day": today, "occasion": s.get("occasion", "casual") if s else "casual",
             "skip": [], "skip_plan": False, "seed": random.randrange(1 << 30)}
        session["today"] = s
    return s


def outfit_from_form(form):
    """{slot: item} from slot=<id> fields, only the current person's clean or dirty items."""
    from .outfits import load_items
    by_id = {p["id"]: p for p in load_items()}
    o = {}
    for slot in R.SLOTS:
        v = form.get(slot, "")
        o[slot] = by_id.get(int(v)) if v.isdigit() else None
        if v and o[slot] is None:
            abort(400)
    if o["base"] is None or o["shoes"] is None:
        abort(400)
    if o["base"]["category"] == "dress":
        o["bottom"] = None
    return o


@bp.route("/")
def index():
    from .outfits import (_body_for_render, full_ctx, ids_of, make_builder, preview_url,
                          rating_of, saved_outfit)
    from .planner import planned_for, worn_on
    s = state()
    today = date.today()
    weather = get_weather(today)
    body = _body_for_render()
    card, notes, planned = None, [], False

    def make_card(o, ctx):
        ids = ids_of(o)
        return {"o": o, "reason": R.explain(o, full_ctx(ctx)) if ctx else "",
                "img": preview_url(o, True, body),
                "img_off": preview_url(o, False, body) if o.get("outer") else None,
                "ids": ",".join(str(o[x]["id"]) for x in R.SLOTS if o.get(x)),
                "rating": rating_of(ids),
                "dirty": [p for p in R.pieces(o) if p.get("laundry") == "dirty"]}

    plan_id = planned_for(today)
    if plan_id and not s["skip_plan"]:
        o = saved_outfit(plan_id)
        if o is not None and o["base"] is not None and o["shoes"] is not None:
            ctx = {"occasion": s["occasion"], **weather} if weather else None
            card, planned = make_card(o, ctx), True
    if card is None and weather:
        ctx = {"occasion": s["occasion"], **weather}
        b = make_builder(ctx, s["seed"])
        skip = {frozenset(x) for x in s["skip"]}
        results = [o for o in b.search() if ids_of(o) not in skip]
        if results:
            card = make_card(results[0], ctx)
        else:
            notes = b.diagnose([]) if not skip else \
                ["No more outfits fit today. Tap another occasion, or add or wash some clothes."]
    worn_today = worn_on(today)
    return render_template("today.html", s=s, today=today, weather=weather, card=card,
                           planned=planned, notes=notes, worn_today=worn_today, R=R,
                           image_url=image_url)


@bp.route("/weather", methods=["POST"])
def set_weather():
    w = request.form.get("weather")
    if w not in R.LAYER_PLAN:
        abort(400)
    rain = request.form.get("rain") == "1"
    db = get_db()
    db.execute("INSERT INTO day_weather (day, weather, rain) VALUES (?, ?, ?) "
               "ON CONFLICT (day) DO UPDATE SET weather = excluded.weather, rain = excluded.rain",
               (date.today().isoformat(), w, int(rain)))
    db.commit()
    s = state()
    s["skip"] = []
    session["today"] = s
    return redirect(url_for("today.index"))


@bp.route("/occasion", methods=["POST"])
def set_occasion():
    occ = request.form.get("occasion")
    if occ not in R.OCCASION_TARGET:
        abort(400)
    s = state()
    s.update(occasion=occ, skip=[])
    session["today"] = s
    return redirect(url_for("today.index"))


@bp.route("/another", methods=["POST"])
def another():
    s = state()
    ids = [int(x) for x in request.form.get("ids", "").split(",") if x.isdigit()]
    if request.form.get("planned") == "1":
        s["skip_plan"] = True
    elif ids:
        s["skip"] = (s["skip"] + [ids])[-MAX_SKIPS:]
    session["today"] = s
    return redirect(url_for("today.index"))


@bp.route("/wear", methods=["POST"])
def wear():
    from .outfits import mark_worn, save_outfit
    s = state()
    weather = get_weather(date.today()) or {"weather": "mild", "rain": False}
    o = outfit_from_form(request.form)
    oid = save_outfit(o, {"occasion": s["occasion"], **weather})
    if not mark_worn(oid):
        flash("Already marked as worn today.")
        return redirect(url_for("today.index"))
    return redirect(url_for("laundry.after", outfit_id=oid, next=url_for("today.index")))
