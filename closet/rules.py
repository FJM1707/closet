"""Every outfit rule lives in this file.

An outfit is: a base top + a bottom, or a dress; plus shoes; plus up to one
middle and one outer piece, depending on the weather.

Hard rules (an outfit that breaks one is never suggested) are in
`violations()` and `slot_problem()`. Soft rules (preferences) are in
`score()`. The short reason shown with each outfit comes from `explain()`.
Tune the constants below to change how outfits are chosen.
"""
from collections import Counter
from datetime import date, timedelta
from itertools import combinations

from .attributes import COLOR_LABEL, PATTERNS, TYPE_DEFAULTS

# --------------------------------------------------------------- occasions
# key, label, target formality (1 Lounge .. 5 Formal)
OCCASIONS = [
    ("home", "Home", 1),
    ("casual", "Casual", 2),
    ("smart", "Smart casual", 3),
    ("work", "Work", 4),
    ("formal", "Formal", 5),
]
OCCASION_TARGET = {k: t for k, _, t in OCCASIONS}
OCCASION_LABEL = {k: label for k, label, _ in OCCASIONS}
FORMALITY_TOLERANCE = 1  # each piece within +/-1 of the occasion
OUTER_FORMALITY_TOLERANCE = 2  # a good coat goes over casual clothes too
MAX_FORMALITY_SPREAD = 2  # most and least formal piece at most 2 apart

# ----------------------------------------------------------------- weather
# key, label, temperature hint
WEATHER = [
    ("hot", "Hot", "25°C+ · 77°F+"),
    ("warm", "Warm", "18–25°C · 64–77°F"),
    ("mild", "Mild", "12–18°C · 54–64°F"),
    ("cool", "Cool", "5–12°C · 41–54°F"),
    ("cold", "Cold", "below 5°C · 41°F"),
]
WEATHER_LABEL = {k: label for k, label, _ in WEATHER}

# mid/outer: "no", "optional" or "yes" (required).
# total: comfortable range for the summed warmth of all clothes except shoes.
LAYER_PLAN = {
    "hot":  {"mid": "no", "outer": "no", "max_piece_warmth": 2, "total": (2, 4)},
    "warm": {"mid": "no", "outer": "optional", "max_piece_warmth": 3, "total": (3, 6)},
    "mild": {"mid": "optional", "outer": "optional", "total": (5, 9)},
    "cool": {"mid": "optional", "outer": "yes", "total": (8, 12)},
    "cold": {"mid": "yes", "outer": "yes", "min_outer_warmth": 4, "total": (11, 17)},
}
RAIN_OUTER_TYPES = {"Raincoat", "Coat", "Puffer jacket", "Jacket", "Leather jacket"}
NO_RAIN_SHOES = {"Sandals"}
NO_COLD_SHOES = {"Sandals"}

# ------------------------------------------------------------------ colors
NEUTRALS = {"white", "cream", "beige", "brown", "black", "charcoal", "grey", "navy", "denim"}
MAX_ACCENT_COLORS = 2  # non-neutral colors per outfit
CLASHING = {frozenset(p) for p in [
    ("red", "pink"), ("red", "orange"), ("orange", "pink"), ("orange", "purple"),
    ("red", "green"), ("burgundy", "orange"),
]}
GOOD_PAIRS = {frozenset(p) for p in [
    ("light_blue", "pink"), ("olive", "burgundy"), ("blue", "yellow"),
    ("teal", "burgundy"), ("green", "light_blue"), ("blue", "orange"),
]}

# ---------------------------------------------------------------- patterns
BOLD_PATTERNS = {key for key, _, bold in PATTERNS if bold}
MAX_BOLD_PATTERNS = 1  # never two bold patterns in one outfit

# ------------------------------------------------------------- repetition
SKIP_OUTFIT_WORN_DAYS = 7  # an outfit worn in the last 7 days is not suggested
RECENT_ITEM_DAYS = 3  # pieces worn this recently are less likely to come up

# ------------------------------------------------- personal style notes
# Each profile can list favorite colors, colors to avoid and how formally
# they usually dress. They arrive in ctx["style"].
FAVORITE_COLOR_BONUS = 0.6  # per piece in a favorite color (counted up to 2)
PREFERRED_FORMALITY_PULL = 0.5  # how far the preference moves the occasion's target

# ------------------------------------------------- laundry, never-pair, ratings
# Dirty pieces are never suggested. Pairs on a person's never-pair list never
# appear together. Thumbs down on an outfit means that exact outfit is not
# suggested again. Ratings also teach preferences (see learn()):
RATED_PAIR_WEIGHT = 0.4         # per net thumb on outfits that had both pieces
RATED_PAIR_CAP = 1.2
RATED_COLOR_PAIR_WEIGHT = 0.25  # per net thumb on outfits with both colors
RATED_COLOR_PAIR_CAP = 0.75
RATED_ITEM_WEIGHT = 0.15        # per net thumb on outfits with the piece
RATED_ITEM_CAP = 0.45

SLOTS = ("base", "bottom", "mid", "outer", "shoes")
SLOT_LABEL = {"base": "Base", "bottom": "Bottom", "mid": "Middle", "outer": "Outer",
              "shoes": "Shoes"}


# ------------------------------------------------------------ piece values

def formality(p):
    """Formality used by the rules: the item's own value, else its type's default."""
    return p["formality"] or TYPE_DEFAULTS.get(p["type"], (2, 2))[0] or 2


def warmth(p):
    return p["warmth"] or TYPE_DEFAULTS.get(p["type"], (2, 2))[1] or 2


def color(p):
    return p["color"] or p["color_suggested"] or ""


def pattern(p):
    return p["pattern"] or "solid"


def style(ctx):
    st = ctx.get("style") or {}
    return {"favorite": set(st.get("favorite") or ()), "avoid": set(st.get("avoid") or ()),
            "formality": st.get("formality") or 0}


def scoring_target(ctx):
    """The occasion's formality, nudged toward how this person usually dresses.

    Only used for preferences: the hard formality limits stay with the occasion.
    """
    target = OCCASION_TARGET[ctx["occasion"]]
    pref = style(ctx)["formality"]
    if not pref:
        return target
    nudged = target + (pref - target) * PREFERRED_FORMALITY_PULL
    return max(target - FORMALITY_TOLERANCE, min(target + FORMALITY_TOLERANCE, nudged))


def plan(ctx):
    pl = dict(LAYER_PLAN[ctx["weather"]])
    if ctx.get("rain") and pl["outer"] == "no":
        pl["outer"] = "optional"  # a rain layer is allowed even when it's warm
    return pl


def pieces(outfit):
    return [outfit[s] for s in SLOTS if outfit.get(s) is not None]


# -------------------------------------------------------------- hard rules

def slot_problem(p, slot, ctx):
    """Why a piece can't fill a slot for this occasion/weather, or None."""
    if p.get("laundry") == "dirty":
        return "dirty"
    if color(p) and color(p) in style(ctx)["avoid"]:
        return "avoided_color"
    target = OCCASION_TARGET[ctx["occasion"]]
    tolerance = OUTER_FORMALITY_TOLERANCE if slot == "outer" else FORMALITY_TOLERANCE
    if abs(formality(p) - target) > tolerance:
        return "formality"
    pl = plan(ctx)
    if slot != "shoes" and "max_piece_warmth" in pl and warmth(p) > pl["max_piece_warmth"]:
        return "too_warm"
    if slot == "outer" and warmth(p) < pl.get("min_outer_warmth", 0):
        return "outer_not_warm"
    if slot == "shoes":
        if ctx.get("rain") and p["type"] in NO_RAIN_SHOES:
            return "rain_shoes"
        if ctx["weather"] == "cold" and p["type"] in NO_COLD_SHOES:
            return "cold_shoes"
    return None


def violations(outfit, ctx, partial=False):
    """Hard-rule problems. partial=True checks only what's filled in so far."""
    out = []
    ps = pieces(outfit)
    if len({p["id"] for p in ps}) != len(ps):
        out.append("same_item_twice")
    fs = [formality(p) for p in ps]
    if fs and max(fs) - min(fs) > MAX_FORMALITY_SPREAD:
        out.append("formality_spread")
    if sum(1 for p in ps if pattern(p) in BOLD_PATTERNS) > MAX_BOLD_PATTERNS:
        out.append("two_bold_patterns")
    accents = {color(p) for p in ps if color(p) and color(p) not in NEUTRALS}
    if len(accents) > MAX_ACCENT_COLORS:
        out.append("too_many_colors")
    if any(frozenset((a, b)) in CLASHING for a in accents for b in accents if a < b):
        out.append("clashing_colors")
    # never a heavier piece under a lighter one
    layers = [outfit.get(s) for s in ("base", "mid", "outer") if outfit.get(s) is not None]
    if any(warmth(inner) > warmth(outer) for i, inner in enumerate(layers)
           for outer in layers[i + 1:]):
        out.append("heavy_under_light")
    never = ctx.get("never_pair") or ()
    if never and any(frozenset((a["id"], b["id"])) in never for a, b in combinations(ps, 2)):
        out.append("never_pair")
    if partial:
        return out
    learned = ctx.get("learned") or {}
    if frozenset(p["id"] for p in ps) in learned.get("disliked", ()):
        out.append("disliked")
    pl = plan(ctx)
    for slot in ("mid", "outer"):
        if pl[slot] == "yes" and outfit.get(slot) is None:
            out.append(f"needs_{slot}")
        if pl[slot] == "no" and outfit.get(slot) is not None:
            out.append(f"no_{slot}")
    total = sum(warmth(p) for p in ps if outfit.get("shoes") is not p)
    lo, hi = pl["total"]
    if total > hi + 2 or total < lo - 2:
        out.append("wrong_warmth")
    return out


def worn_recently(outfit, worn_sets, today=None):
    """worn_sets: list of (date, frozenset of item ids) from the wear log."""
    today = today or date.today()
    ids = frozenset(p["id"] for p in pieces(outfit))
    cutoff = today - timedelta(days=SKIP_OUTFIT_WORN_DAYS)
    return any(d > cutoff and s == ids for d, s in worn_sets)


# ----------------------------------------------------------- from ratings

def learn(ratings, by_id):
    """Turn thumbs up/down into preferences.

    ratings: [(frozenset of item ids, +1 or -1)]; by_id: {id: item}.
    """
    pair, color_pair, item = Counter(), Counter(), Counter()
    disliked, liked = set(), set()
    for ids, value in ratings:
        (disliked if value < 0 else liked).add(frozenset(ids))
        ps = [by_id[i] for i in ids if i in by_id]
        for a, b in combinations(ps, 2):
            pair[frozenset((a["id"], b["id"]))] += value
            ca, cb = color(a), color(b)
            if ca and cb and ca != cb:
                color_pair[frozenset((ca, cb))] += value
        for p in ps:
            item[p["id"]] += value
    return {"pair": pair, "color_pair": color_pair, "item": item,
            "disliked": disliked, "liked": liked}


def _capped(n, weight, cap):
    return max(-cap, min(cap, n * weight))


def rating_score(ps, learned):
    if not learned:
        return 0.0
    s = 0.0
    for a, b in combinations(ps, 2):
        s += _capped(learned["pair"].get(frozenset((a["id"], b["id"])), 0),
                     RATED_PAIR_WEIGHT, RATED_PAIR_CAP)
        ca, cb = color(a), color(b)
        if ca and cb and ca != cb:
            s += _capped(learned["color_pair"].get(frozenset((ca, cb)), 0),
                         RATED_COLOR_PAIR_WEIGHT, RATED_COLOR_PAIR_CAP)
    for p in ps:
        s += _capped(learned["item"].get(p["id"], 0), RATED_ITEM_WEIGHT, RATED_ITEM_CAP)
    return s


# -------------------------------------------------------------- soft rules

def color_score(ps):
    cols = [color(p) for p in ps if color(p)]
    accents = sorted({c for c in cols if c not in NEUTRALS})
    if not accents:
        return 1.0  # all neutrals: always works
    if len(accents) == 1:
        repeats = sum(1 for c in cols if c == accents[0])
        return 2.0 if repeats == 1 else 1.0  # one accent color is the sweet spot
    return 1.5 if frozenset(accents) in GOOD_PAIRS else -0.5


def score(outfit, ctx, last_worn=None, today=None):
    """Higher is better. last_worn: {item_id: date}."""
    today = today or date.today()
    ps = pieces(outfit)
    target = scoring_target(ctx)
    s = -0.6 * sum(abs(formality(p) - target) for p in ps)
    favs = style(ctx)["favorite"]
    s += FAVORITE_COLOR_BONUS * min(2, sum(1 for p in ps if color(p) in favs))

    lo, hi = plan(ctx)["total"]
    total = sum(warmth(p) for p in ps if outfit.get("shoes") is not p)
    s -= max(0, lo - total, total - hi) * 1.0
    s -= abs(total - (lo + hi) / 2) * 0.15

    s += color_score(ps)
    if any(pattern(p) in BOLD_PATTERNS for p in ps):
        s += 0.3  # one bold piece adds interest

    if ctx.get("rain") and outfit.get("outer") is not None \
            and outfit["outer"]["type"] in RAIN_OUTER_TYPES:
        s += 1.0
    if plan(ctx)["mid"] == "optional" and plan(ctx)["outer"] == "optional":
        if outfit.get("mid") is not None or outfit.get("outer") is not None:
            s += 0.4  # in between weather: one extra layer is handy

    s += rating_score(ps, ctx.get("learned"))

    if last_worn:
        recent = today - timedelta(days=RECENT_ITEM_DAYS)
        s -= 0.8 * sum(1 for p in ps if last_worn.get(p["id"]) and last_worn[p["id"]] > recent)
    return s


# ------------------------------------------------------------------ reason

def _name(p):
    c = COLOR_LABEL.get(color(p), "")
    t = p["type"] or p["name"] or p["category"]
    return f"{c} {t}".strip().lower() if c else t.lower()


def explain(outfit, ctx):
    """One short sentence: formality, color and weather."""
    parts = []
    parts.append(f"{OCCASION_LABEL[ctx['occasion']]} level throughout")
    ps = pieces(outfit)
    accents = [p for p in ps if color(p) and color(p) not in NEUTRALS]
    if not accents:
        parts.append("all neutral colors")
    elif len({color(p) for p in accents}) == 1:
        parts.append(f"the {_name(accents[0])} is the one pop of color")
    else:
        parts.append(" and ".join(sorted({COLOR_LABEL[color(p)].lower() for p in accents}))
                     + " work together")
    favs = style(ctx)["favorite"]
    fav = [p for p in ps if color(p) in favs]
    if fav:
        parts.append(f"your favorite {COLOR_LABEL[color(fav[0])].lower()} "
                     f"in the {(fav[0]['type'] or fav[0]['category']).lower()}")
    bold = [p for p in ps if pattern(p) in BOLD_PATTERNS]
    if bold:
        parts.append(f"one bold pattern ({_name(bold[0])})")
    layers = [outfit[s] for s in ("mid", "outer") if outfit.get(s) is not None]
    w = WEATHER_LABEL[ctx["weather"]].lower()
    if layers:
        parts.append(" and ".join(_name(p) for p in layers) + f" for {w} weather")
    else:
        parts.append(f"light enough for {w} weather")
    if ctx.get("rain") and outfit.get("outer") is not None \
            and outfit["outer"]["type"] in RAIN_OUTER_TYPES:
        parts.append("covered for rain")
    learned = ctx.get("learned")
    if learned and any(learned["pair"].get(frozenset((a["id"], b["id"])), 0) > 0
                       for a, b in combinations(ps, 2)):
        parts.insert(1, "pairs you gave a thumbs up")
    text = "; ".join(parts[:4])
    return text[0].upper() + text[1:] + "."


# --------------------------------------------------------------- diagnosis

SLOT_NEED = {
    "base": "tops (set as base) or dresses",
    "bottom": "bottoms",
    "shoes": "shoes",
    "mid": "middle layers",
    "outer": "outer layers",
}
VIOLATION_TEXT = {
    "two_bold_patterns": "the pieces that fit would put two bold patterns together",
    "too_many_colors": "the pieces that fit have too many bright colors together",
    "clashing_colors": "the pieces that fit have clashing colors",
    "heavy_under_light": "the warm pieces would end up under lighter ones",
    "formality_spread": "the pieces that fit are too far apart in formality",
    "wrong_warmth": "the pieces that fit add up too warm or too cool for the weather",
    "worn": "everything that fits was worn in the last 7 days",
    "never_pair": "the pieces that fit include pairs on your never-pair list",
    "disliked": "the outfits that fit all got a thumbs down",
}


def missing_message(slot, ctx, reasons):
    """What to add when no piece fits a slot."""
    occ = OCCASION_LABEL[ctx["occasion"]].lower()
    w = WEATHER_LABEL[ctx["weather"]].lower()
    need = SLOT_NEED[slot]
    if not reasons:
        return f"Add some {need}: there are none in the closet yet."
    top = max(set(reasons), key=reasons.count)
    if top == "formality":
        return f"Add {need} for {occ}: the ones you have are too dressy or too casual."
    if top == "too_warm":
        return f"Add lighter {need} for {w} weather."
    if top == "outer_not_warm":
        return f"Add a warm outer layer (warmth 4+) for {occ} outfits in {w} weather."
    if top == "dirty":
        return f"Your {need} that would fit are in the laundry."
    if top == "avoided_color":
        return f"Add {need} in colors you like: the ones that fit are in colors you avoid."
    if top in ("rain_shoes", "cold_shoes"):
        return f"Add closed shoes for {w}{' and rainy' if ctx.get('rain') else ''} weather."
    return f"Add more {need}."
