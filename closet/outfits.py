"""Outfits screen: suggest three outfits, swap or lock pieces, save, mark worn.

The rules themselves are in rules.py; this file searches for combinations
that pass them and handles the screen.
"""
import heapq
import itertools
import random
import uuid
from collections import Counter
from datetime import date, timedelta

from flask import (
    Blueprint, abort, current_app, flash, redirect, render_template, request,
    send_file, session, url_for,
)

from . import render as rendermod
from . import rules as R
from .db import get_db
from .items import image_url
from .profiles import pid, style_notes

bp = Blueprint("outfits", __name__, url_prefix="/outfits")

N_OUTFITS = 3
PER_SLOT = 8      # best candidates per slot to combine (keeps the search fast on a Pi)
KEEP = 400        # best combinations kept while searching
CACHE_FILES = 600  # rendered previews kept on disk

SLOT_FILTERS = {
    "base": lambda p: p["category"] in ("top", "dress") and p["wear_base"],
    "bottom": lambda p: p["category"] == "bottom",
    "mid": lambda p: bool(p["wear_mid"]),
    "outer": lambda p: bool(p["wear_outer"]),
    "shoes": lambda p: p["category"] == "shoes",
}


# ------------------------------------------------------------------ data

def load_items():
    rows = get_db().execute("SELECT * FROM item WHERE profile_id = ?", (pid(),)).fetchall()
    return [dict(r) for r in rows]


def wear_history(today=None):
    """({item_id: last worn date}, [(date, frozenset of item ids)] for recent wears)."""
    today = today or date.today()
    db = get_db()
    last = {r["item_id"]: date.fromisoformat(r["d"]) for r in db.execute(
        "SELECT item_id, MAX(worn_on) AS d FROM wear_log WHERE profile_id = ? GROUP BY item_id",
        (pid(),))}
    since = (today - timedelta(days=R.SKIP_OUTFIT_WORN_DAYS + 1)).isoformat()
    events = {}
    for r in db.execute(
            "SELECT event_id, worn_on, item_id FROM wear_log WHERE profile_id = ? AND worn_on > ?",
            (pid(), since)):
        d, ids = events.setdefault(r["event_id"], (date.fromisoformat(r["worn_on"]), set()))
        ids.add(r["item_id"])
    return last, [(d, frozenset(ids)) for d, ids in events.values()]


def ids_of(outfit):
    return frozenset(p["id"] for p in R.pieces(outfit))


# --------------------------------------------------------------- builder

class Builder:
    def __init__(self, items, ctx, last_worn, worn_sets, seed, today=None):
        self.ctx = ctx
        self.last_worn = last_worn
        self.worn_sets = worn_sets
        self.today = today or date.today()
        rng = random.Random(seed)
        self.jitter = {p["id"]: rng.uniform(0, 0.6) for p in items}
        self.by_id = {p["id"]: p for p in items}
        self.rejects = Counter()
        target = R.scoring_target(ctx)
        self.all, self.reasons = {}, {}
        for slot, eligible in SLOT_FILTERS.items():
            good, why = [], []
            for p in items:
                if not eligible(p):
                    continue
                problem = R.slot_problem(p, slot, ctx)
                (why if problem else good).append(problem or p)
            good.sort(key=lambda p: self._piece_score(p, target), reverse=True)
            self.all[slot], self.reasons[slot] = good, why

    def _piece_score(self, p, target):
        s = -0.6 * abs(R.formality(p) - target) + self.jitter[p["id"]]
        if R.color(p) in R.style(self.ctx)["favorite"]:
            s += R.FAVORITE_COLOR_BONUS
        lw = self.last_worn.get(p["id"])
        if lw and lw > self.today - timedelta(days=R.RECENT_ITEM_DAYS):
            s -= 0.8
        return s

    def score(self, outfit):
        return R.score(outfit, self.ctx, self.last_worn, self.today) + \
            sum(self.jitter[p["id"]] for p in R.pieces(outfit)) * 0.5

    def check(self, outfit):
        """First problem with a complete outfit, or None."""
        v = R.violations(outfit, self.ctx)
        if v:
            return v[0]
        if R.worn_recently(outfit, self.worn_sets, self.today):
            return "worn"
        return None

    def _options(self, slot, locks):
        if slot in locks:
            return [locks[slot]]
        cands = self.all[slot][:PER_SLOT]
        if slot in ("mid", "outer"):
            need = R.plan(self.ctx)[slot]
            if need == "no":
                return [None]
            if need == "optional":
                return [None] + cands
        return cands

    def search(self, locks=None):
        """All valid outfits (best first) that keep the locked pieces."""
        locks = locks or {}
        heap, counter = [], itertools.count()
        for base in self._options("base", locks):
            is_dress = base["category"] == "dress"
            if is_dress and locks.get("bottom") is not None:
                continue
            bottoms = [None] if is_dress else self._options("bottom", locks)
            for bottom in bottoms:
                if not is_dress and bottom is None:
                    continue
                o = {"base": base, "bottom": bottom}
                if self._prune(o):
                    continue
                for mid in self._options("mid", locks):
                    o2 = {**o, "mid": mid}
                    if mid is not None and self._prune(o2):
                        continue
                    for outer in self._options("outer", locks):
                        o3 = {**o2, "outer": outer}
                        if outer is not None and self._prune(o3):
                            continue
                        for shoes in self._options("shoes", locks):
                            full = {**o3, "shoes": shoes}
                            problem = self.check(full)
                            if problem:
                                self.rejects[problem] += 1
                                continue
                            item = (self.score(full), next(counter), full)
                            if len(heap) < KEEP:
                                heapq.heappush(heap, item)
                            else:
                                heapq.heappushpop(heap, item)
        return [o for _, _, o in sorted(heap, reverse=True)]

    def _prune(self, partial):
        v = R.violations(partial, self.ctx, partial=True)
        if v:
            self.rejects[v[0]] += 1
        return bool(v)

    def alternatives(self, outfit, slot):
        """Valid replacements for one slot, best first (may include None)."""
        cur = outfit.get(slot)
        pool = list(self.all[slot])
        if slot == "base" and cur is not None:
            pool = [p for p in pool if (p["category"] == "dress") == (cur["category"] == "dress")]
        if slot in ("mid", "outer") and R.plan(self.ctx)[slot] != "yes":
            pool = [None] + pool
        out = []
        for p in pool:
            o = {**outfit, slot: p}
            if self.check(o) is None:
                out.append((self.score(o), p))
        out.sort(key=lambda sp: sp[0], reverse=True)
        return [p for _, p in out]

    def diagnose(self, found):
        """Plain-language notes on what's missing."""
        notes = []
        tops = [p for p in self.all["base"] if p["category"] == "top"]
        dresses = [p for p in self.all["base"] if p["category"] == "dress"]
        if not dresses and not tops:
            notes.append(R.missing_message("base", self.ctx, self.reasons["base"]))
        if not dresses and not self.all["bottom"]:
            notes.append(R.missing_message("bottom", self.ctx, self.reasons["bottom"]))
        if not self.all["shoes"]:
            notes.append(R.missing_message("shoes", self.ctx, self.reasons["shoes"]))
        pl = R.plan(self.ctx)
        for slot in ("mid", "outer"):
            if pl[slot] == "yes" and not self.all[slot]:
                notes.append(R.missing_message(slot, self.ctx, self.reasons[slot]))
        if notes:
            return notes
        if not found:
            if self.rejects:
                key = self.rejects.most_common(1)[0][0]
                text = R.VIOLATION_TEXT.get(key)
                if key.startswith("needs_"):
                    text = None
                if text:
                    return [f"Couldn't make an outfit: {text}. Add a few more pieces "
                            "(plain, neutral ones mix with almost anything)."]
            return ["Couldn't make an outfit from what's in the closet. Add more pieces."]
        if len(found) < N_OUTFITS:
            needed = ["shoes", "bottom" if not dresses else "base"]
            if pl["outer"] == "yes":
                needed.append("outer")
            weakest = min(needed, key=lambda s: len(self.all[s]))
            return [f"Only {len(found)} outfit{'s' if len(found) != 1 else ''} fit. "
                    f"Add more {R.SLOT_NEED[weakest]} for more variety."]
        return []


def pick(results, n, avoid=()):
    """Best outfits that don't repeat each other too much."""
    chosen, seen = [], set(avoid)
    for max_shared in (2, 3, 99):
        for o in results:
            ids = ids_of(o)
            if ids in seen:
                continue
            if all(len(ids & ids_of(c)) <= max_shared for c in chosen):
                chosen.append(o)
                seen.add(ids)
                if len(chosen) == n:
                    return chosen
    return chosen


# ----------------------------------------------------------------- draft

def to_draft(outfit, locked=()):
    return {"slots": {s: (outfit[s]["id"] if outfit.get(s) else None) for s in R.SLOTS},
            "locked": list(locked), "saved_id": None, "worn": False}


def resolve(d, by_id):
    o = {s: by_id.get(i) if i else None for s, i in d["slots"].items()}
    missing = any(i and i not in by_id for i in d["slots"].values())
    return o, missing


def items_key(ids):
    return ",".join(str(i) for i in sorted(ids))


def feedback_ctx(items):
    """Never-pair list and what the ratings taught, for the current person."""
    db = get_db()
    never = {frozenset((r["item_a"], r["item_b"])) for r in db.execute(
        "SELECT item_a, item_b FROM never_pair WHERE profile_id = ?", (pid(),))}
    ratings = [(frozenset(int(x) for x in r["items_key"].split(",") if x), r["value"])
               for r in db.execute("SELECT items_key, value FROM rating WHERE profile_id = ?",
                                   (pid(),))]
    return {"never_pair": never, "learned": R.learn(ratings, {p["id"]: p for p in items})}


def full_ctx(ctx, items=None):
    """Occasion/weather plus the current person's style notes and feedback."""
    items = load_items() if items is None else items
    return {**ctx, "style": style_notes(), **feedback_ctx(items)}


def rating_of(ids):
    row = get_db().execute("SELECT value FROM rating WHERE profile_id = ? AND items_key = ?",
                           (pid(), items_key(ids))).fetchone()
    return row["value"] if row else 0


def make_builder(ctx, seed, items=None):
    items = load_items() if items is None else items
    last, worn = wear_history()
    return Builder(items, full_ctx(ctx, items), last, worn, seed)


def regenerate(builder, d, avoid):
    o, _ = resolve(d, builder.by_id)
    locks = {s: o[s] for s in d["locked"] if o.get(s) is not None}
    found = pick(builder.search(locks), 1, avoid=avoid)
    if not found:
        return None
    return to_draft(found[0], locked=list(locks))


def ctx_from_form(form):
    occ = form.get("occasion")
    weather = form.get("weather")
    if occ not in R.OCCASION_TARGET or weather not in R.LAYER_PLAN:
        return None
    return {"occasion": occ, "weather": weather, "rain": form.get("rain") == "1"}


def _draft():
    d = session.get("draft")
    if not d or d.get("profile_id") != pid():
        abort(400)
    return d


def _outfit_index(d, n):
    if not 0 <= n < len(d["outfits"]):
        abort(404)
    return d["outfits"][n]


def save_outfit(o, ctx):
    """Save an outfit (or find the same one already saved). Returns its id."""
    db = get_db()
    want = {s: o[s]["id"] for s in R.SLOTS if o.get(s) is not None}
    for r in db.execute("SELECT id FROM outfit WHERE profile_id = ?", (pid(),)).fetchall():
        have = {x["slot"]: x["item_id"] for x in db.execute(
            "SELECT slot, item_id FROM outfit_item WHERE outfit_id = ?", (r["id"],))}
        if have == want:
            return r["id"]
    cur = db.execute(
        "INSERT INTO outfit (profile_id, occasion, weather, rain, reason) VALUES (?, ?, ?, ?, ?)",
        (pid(), ctx["occasion"], ctx["weather"], int(ctx.get("rain", False)),
         R.explain(o, full_ctx(ctx))),
    )
    oid = cur.lastrowid
    for slot, item_id in want.items():
        db.execute("INSERT INTO outfit_item (outfit_id, slot, item_id) VALUES (?, ?, ?)",
                   (oid, slot, item_id))
    db.commit()
    return oid


def saved_outfit(oid):
    """{slot: item or None} for a saved outfit of the current person, or None."""
    db = get_db()
    if not db.execute("SELECT 1 FROM outfit WHERE id = ? AND profile_id = ?", (oid, pid())).fetchone():
        return None
    by_id = {p["id"]: p for p in load_items()}
    o = {s: None for s in R.SLOTS}
    for r in db.execute("SELECT slot, item_id FROM outfit_item WHERE outfit_id = ?", (oid,)):
        o[r["slot"]] = by_id.get(r["item_id"])
    return o


def _save(d, entry, by_id):
    if entry["saved_id"]:
        return entry["saved_id"]
    o, _ = resolve(entry, by_id)
    entry["saved_id"] = save_outfit(o, d["ctx"])
    return entry["saved_id"]


def mark_worn(outfit_id):
    """Log every piece of a saved outfit as worn today. Returns False if already logged."""
    db = get_db()
    today = date.today().isoformat()
    if db.execute("SELECT 1 FROM wear_log WHERE outfit_id = ? AND worn_on = ?",
                  (outfit_id, today)).fetchone():
        return False
    event = uuid.uuid4().hex
    items = db.execute("SELECT item_id FROM outfit_item WHERE outfit_id = ?", (outfit_id,)).fetchall()
    for r in items:
        db.execute(
            "INSERT INTO wear_log (profile_id, event_id, outfit_id, item_id, worn_on) "
            "VALUES (?, ?, ?, ?, ?)", (pid(), event, outfit_id, r["item_id"], today))
    db.commit()
    return True


# ---------------------------------------------------------------- routes

def _body_for_render():
    from .body import get_body
    body = get_body()
    return body if body is not None and body["landmarks"] else None


def preview_url(o, outer=True, body=None):
    args = {s: o[s]["id"] for s in R.SLOTS if o.get(s) is not None}
    args["outer_on"] = 1 if outer else 0
    args["v"] = rendermod.cache_key(o, body, outer)[:12]  # changes when anything changes
    return url_for("outfits.preview", **args)


@bp.route("/")
def index():
    d = session.get("draft")
    if d and d.get("profile_id") != pid():
        d = None  # suggestions made for someone else
    cards = []
    dropped = 0
    body = _body_for_render()
    if d:
        by_id = {p["id"]: p for p in load_items()}
        for n, entry in enumerate(d["outfits"]):
            o, missing = resolve(entry, by_id)
            if missing:
                dropped += 1
                continue
            cards.append({
                "n": n, "o": o, "entry": entry, "reason": R.explain(o, full_ctx(d["ctx"])),
                "img": preview_url(o, True, body),
                "img_off": preview_url(o, False, body) if o.get("outer") else None,
                "ids": ",".join(str(o[s]["id"]) for s in R.SLOTS if o.get(s)),
                "rating": rating_of(ids_of(o)),
            })
    plan_day = session.get("plan_day")
    return render_template(
        "outfits.html", plan_day=date.fromisoformat(plan_day) if plan_day else None, draft=d, cards=cards, R=R, image_url=image_url, dropped=dropped,
        ctx=(d or {}).get("ctx") or {"occasion": "casual", "weather": "mild", "rain": False},
    )


@bp.route("/suggest", methods=["POST"])
def suggest():
    ctx = ctx_from_form(request.form)
    if ctx is None:
        flash("Pick an occasion and the weather.")
        return redirect(url_for("outfits.index"))
    seed = random.randrange(1 << 30)
    b = make_builder(ctx, seed)
    found = pick(b.search(), N_OUTFITS)
    session["draft"] = {"profile_id": pid(), "ctx": ctx, "seed": seed,
                        "outfits": [to_draft(o) for o in found],
                        "notes": b.diagnose(found)}
    return redirect(url_for("outfits.index"))


@bp.route("/again", methods=["POST"])
def again():
    d = _draft()
    d["seed"] = random.randrange(1 << 30)
    b = make_builder(d["ctx"], d["seed"])
    avoid = {ids_of(resolve(e, b.by_id)[0]) for e in d["outfits"]}
    new = []
    for entry in d["outfits"] or [{"slots": {s: None for s in R.SLOTS}, "locked": []}]:
        r = regenerate(b, entry, avoid)
        if r:
            new.append(r)
            avoid.add(ids_of(resolve(r, b.by_id)[0]))
    while len(new) < N_OUTFITS:
        r = regenerate(b, {"slots": {s: None for s in R.SLOTS}, "locked": []}, avoid)
        if not r:
            break
        new.append(r)
        avoid.add(ids_of(resolve(r, b.by_id)[0]))
    if new:
        d["outfits"] = new
        d["notes"] = b.diagnose([1] * len(new))
    else:
        flash("No new outfits fit. Try unlocking a piece or adding more clothes.")
    session["draft"] = d
    return redirect(url_for("outfits.index"))


@bp.route("/<int:n>/new", methods=["POST"])
def new_one(n):
    d = _draft()
    entry = _outfit_index(d, n)
    b = make_builder(d["ctx"], random.randrange(1 << 30))
    avoid = {ids_of(resolve(e, b.by_id)[0]) for e in d["outfits"]}
    r = regenerate(b, entry, avoid)
    if r is None:
        flash("No other outfit fits with those locked pieces.")
    else:
        d["outfits"][n] = r
        session["draft"] = d
    return redirect(url_for("outfits.index", _anchor=f"outfit-{n}"))


@bp.route("/<int:n>/swap/<slot>", methods=["POST"])
def swap(n, slot):
    if slot not in R.SLOTS:
        abort(404)
    d = _draft()
    entry = _outfit_index(d, n)
    b = make_builder(d["ctx"], d["seed"])
    o, _ = resolve(entry, b.by_id)
    if slot == "bottom" and o["base"] is not None and o["base"]["category"] == "dress":
        abort(400)
    if slot in entry["locked"]:
        flash("Unlock that piece first.")
        return redirect(url_for("outfits.index", _anchor=f"outfit-{n}"))
    alts = b.alternatives(o, slot)
    cur = o.get(slot)
    ids = [p["id"] if p else None for p in alts]
    cur_id = cur["id"] if cur else None
    if not alts or ids == [cur_id]:
        flash(f"No other {R.SLOT_LABEL[slot].lower()} piece fits this outfit.")
        return redirect(url_for("outfits.index", _anchor=f"outfit-{n}"))
    i = ids.index(cur_id) if cur_id in ids else -1
    choice = alts[(i + 1) % len(alts)]
    entry["slots"][slot] = choice["id"] if choice else None
    entry["locked"] = [s for s in entry["locked"] if s != slot or choice is not None]
    entry["saved_id"], entry["worn"] = None, False
    session["draft"] = d
    return redirect(url_for("outfits.index", _anchor=f"outfit-{n}"))


@bp.route("/<int:n>/lock/<slot>", methods=["POST"])
def lock(n, slot):
    if slot not in R.SLOTS:
        abort(404)
    d = _draft()
    entry = _outfit_index(d, n)
    if entry["slots"].get(slot):
        if slot in entry["locked"]:
            entry["locked"].remove(slot)
        else:
            entry["locked"].append(slot)
        session["draft"] = d
    return redirect(url_for("outfits.index", _anchor=f"outfit-{n}"))


@bp.route("/<int:n>/save", methods=["POST"])
def save(n):
    d = _draft()
    entry = _outfit_index(d, n)
    by_id = {p["id"]: p for p in load_items()}
    if entry["saved_id"]:
        flash("That outfit is already saved.")
    else:
        _save(d, entry, by_id)
        session["draft"] = d
        flash("Outfit saved.")
    return redirect(url_for("outfits.index", _anchor=f"outfit-{n}"))


@bp.route("/<int:n>/worn", methods=["POST"])
def worn(n):
    d = _draft()
    entry = _outfit_index(d, n)
    by_id = {p["id"]: p for p in load_items()}
    oid = _save(d, entry, by_id)
    mark_worn(oid)
    entry["worn"] = True
    session["draft"] = d
    return redirect(url_for("laundry.after", outfit_id=oid,
                            next=url_for("outfits.index", _anchor=f"outfit-{n}")))


@bp.route("/<int:n>/plan", methods=["POST"])
def plan_it(n):
    d = _draft()
    entry = _outfit_index(d, n)
    day = session.get("plan_day")
    if not day:
        abort(400)
    by_id = {p["id"]: p for p in load_items()}
    oid = _save(d, entry, by_id)
    session["draft"] = d
    from .planner import set_plan
    set_plan(date.fromisoformat(day), oid)
    session.pop("plan_day", None)
    flash("Planned.")
    return redirect(url_for("planner.day", day=day))


@bp.route("/saved")
def saved():
    db = get_db()
    by_id = {p["id"]: p for p in load_items()}
    rows = db.execute(
        "SELECT o.*, (SELECT MAX(worn_on) FROM wear_log w WHERE w.outfit_id = o.id) AS last_worn, "
        "(SELECT COUNT(DISTINCT event_id) FROM wear_log w WHERE w.outfit_id = o.id) AS times "
        "FROM outfit o WHERE o.profile_id = ? ORDER BY o.id DESC", (pid(),)).fetchall()
    cards = []
    body = _body_for_render()
    for r in rows:
        slots = {s: None for s in R.SLOTS}
        for it in db.execute("SELECT slot, item_id FROM outfit_item WHERE outfit_id = ?", (r["id"],)):
            slots[it["slot"]] = by_id.get(it["item_id"])
        o = slots
        complete = o["base"] is not None and o["shoes"] is not None
        reason = r["reason"]
        if complete and r["occasion"] in R.OCCASION_TARGET and r["weather"] in R.LAYER_PLAN:
            reason = R.explain(o, full_ctx({"occasion": r["occasion"], "weather": r["weather"],
                                            "rain": bool(r["rain"])}, items=list(by_id.values())))
        cards.append({"row": r, "o": o, "complete": complete, "reason": reason,
                      "rating": rating_of(ids_of(o)) if o["base"] is not None else 0,
                      "img": preview_url(o, True, body) if o["base"] is not None else None,
                      "ids": ",".join(str(o[s]["id"]) for s in R.SLOTS if o.get(s))})
    return render_template("outfits_saved.html", cards=cards, R=R)


@bp.route("/saved/<int:oid>/worn", methods=["POST"])
def saved_worn(oid):
    if not get_db().execute("SELECT 1 FROM outfit WHERE id = ? AND profile_id = ?",
                            (oid, pid())).fetchone():
        abort(404)
    if not mark_worn(oid):
        flash("Already marked as worn today.")
        return redirect(url_for("outfits.saved"))
    return redirect(url_for("laundry.after", outfit_id=oid, next=url_for("outfits.saved")))


@bp.route("/saved/<int:oid>/delete", methods=["POST"])
def saved_delete(oid):
    db = get_db()
    db.execute("DELETE FROM outfit WHERE id = ? AND profile_id = ?", (oid, pid()))
    db.commit()
    flash("Saved outfit deleted. Its wear history is kept.")
    return redirect(url_for("outfits.saved"))


@bp.route("/preview")
def preview():
    by_id = {p["id"]: p for p in load_items()}
    o = {}
    for s in R.SLOTS:
        v = request.args.get(s, "")
        o[s] = by_id.get(int(v)) if v.isdigit() else None
        if v and o[s] is None:
            abort(404)
    if o["base"] is None:
        abort(404)
    body = _body_for_render()
    cache = current_app.config["DATA_DIR"] / "cache" / "renders"
    path = rendermod.render(o, body, current_app.config["MEDIA_DIR"], cache,
                            show_outer=request.args.get("outer_on") != "0")
    _prune_cache(cache)
    return send_file(path, mimetype="image/webp", max_age=24 * 3600)


def _prune_cache(cache):
    files = list(cache.glob("*.webp"))
    if len(files) > CACHE_FILES:
        files.sort(key=lambda p: p.stat().st_mtime)
        for f in files[: len(files) - CACHE_FILES]:
            f.unlink(missing_ok=True)
