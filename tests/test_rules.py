"""Unit tests for rules.py (no database)."""
from datetime import date, timedelta

from closet import rules as R

_ids = iter(range(1, 10_000))


def P(category, type_="", color="", pattern="solid", formality=2, warmth=2, **kw):
    d = {"id": next(_ids), "category": category, "type": type_, "name": "", "color": color,
         "color_suggested": "", "pattern": pattern, "formality": formality, "warmth": warmth,
         "wear_base": 0, "wear_mid": 0, "wear_outer": 0}
    d.update(kw)
    return d


CASUAL_MILD = {"occasion": "casual", "weather": "mild", "rain": False}


def outfit(**slots):
    o = {s: None for s in R.SLOTS}
    o.update(slots)
    return o


def test_top_and_bottom_with_shoes_is_valid():
    o = outfit(base=P("top", "T-shirt", "white"), bottom=P("bottom", "Jeans", "denim", warmth=3),
               shoes=P("shoes", "Sneakers", "white"))
    assert R.violations(o, CASUAL_MILD) == []


def test_dress_needs_no_bottom():
    o = outfit(base=P("dress", "Casual dress", "red"), shoes=P("shoes", "Flats", "black"),
               mid=P("mid", "Cardigan", "cream", warmth=3))
    assert R.violations(o, CASUAL_MILD) == []


def test_two_bold_patterns_rejected():
    o = outfit(base=P("top", pattern="stripes"), bottom=P("bottom", pattern="floral", warmth=3),
               shoes=P("shoes"))
    assert "two_bold_patterns" in R.violations(o, CASUAL_MILD)
    o["bottom"]["pattern"] = "subtle"
    assert "two_bold_patterns" not in R.violations(o, CASUAL_MILD)


def test_heavy_piece_never_under_lighter():
    o = outfit(base=P("top", warmth=4), bottom=P("bottom", warmth=3), shoes=P("shoes"),
               outer=P("outer", warmth=3))
    assert "heavy_under_light" in R.violations(o, {**CASUAL_MILD, "weather": "cool"})
    o2 = outfit(base=P("top", warmth=2), mid=P("mid", warmth=4), outer=P("outer", warmth=3),
                bottom=P("bottom", warmth=3), shoes=P("shoes"))
    assert "heavy_under_light" in R.violations(o2, {**CASUAL_MILD, "weather": "cool"})


def test_weather_layers():
    base = dict(base=P("top", warmth=1), bottom=P("bottom", warmth=2), shoes=P("shoes"))
    hot = {**CASUAL_MILD, "weather": "hot"}
    assert R.violations(outfit(**base), hot) == []
    assert "no_mid" in R.violations(outfit(**base, mid=P("mid", warmth=2)), hot)
    cold = {**CASUAL_MILD, "weather": "cold"}
    v = R.violations(outfit(**base), cold)
    assert "needs_mid" in v and "needs_outer" in v
    assert R.slot_problem(P("outer", "Jacket", warmth=3), "outer", cold) == "outer_not_warm"
    assert R.slot_problem(P("top", warmth=3), "base", hot) == "too_warm"


def test_rain_allows_outer_in_warm_weather_and_bans_sandals():
    rain = {**CASUAL_MILD, "weather": "warm", "rain": True}
    assert R.plan(rain)["outer"] == "optional"
    assert R.plan({**CASUAL_MILD, "weather": "hot", "rain": True})["outer"] == "optional"
    assert R.slot_problem(P("shoes", "Sandals"), "shoes", rain) == "rain_shoes"


def test_colors():
    o = outfit(base=P("top", color="red"), bottom=P("bottom", color="pink", warmth=3), shoes=P("shoes"))
    assert "clashing_colors" in R.violations(o, CASUAL_MILD)
    o = outfit(base=P("top", color="green"), bottom=P("bottom", color="yellow", warmth=3),
               shoes=P("shoes", color="purple"))
    assert "too_many_colors" in R.violations(o, CASUAL_MILD)
    neutral = [P("top", color="white"), P("bottom", color="navy")]
    one_pop = [P("top", color="red"), P("bottom", color="navy")]
    good_pair = [P("top", color="pink"), P("bottom", color="light_blue")]
    other_pair = [P("top", color="green"), P("bottom", color="yellow")]
    assert R.color_score(one_pop) > R.color_score(good_pair) > R.color_score(neutral) > \
        R.color_score(other_pair)


def test_formality():
    work = {**CASUAL_MILD, "occasion": "work"}
    assert R.slot_problem(P("shoes", "Loafers", formality=4), "shoes", work) is None
    assert R.slot_problem(P("shoes", "Sneakers", formality=2), "shoes", work) == "formality"
    assert R.slot_problem(P("outer", "Coat", formality=4), "outer", {**CASUAL_MILD}) is None
    assert R.slot_problem(P("top", "Tank top", formality=1), "base", work) == "formality"
    o = outfit(base=P("top", formality=1), bottom=P("bottom", formality=4, warmth=3), shoes=P("shoes", formality=2))
    assert "formality_spread" in R.violations(o, CASUAL_MILD)


def test_type_defaults_fill_missing_values():
    p = P("outer", "Coat", formality=0, warmth=0)
    assert (R.formality(p), R.warmth(p)) == (4, 5)


def test_worn_recently_window():
    o = outfit(base=P("top"), bottom=P("bottom"), shoes=P("shoes"))
    ids = frozenset(p["id"] for p in R.pieces(o))
    today = date(2027, 1, 10)
    assert R.worn_recently(o, [(today - timedelta(days=6), ids)], today)
    assert not R.worn_recently(o, [(today - timedelta(days=7), ids)], today)
    assert not R.worn_recently(o, [(today, ids | {999})], today)


def test_explain_is_short_and_specific():
    o = outfit(base=P("top", "Shirt", "white"), bottom=P("bottom", "Chinos", "beige", warmth=3),
               mid=P("mid", "Sweater", "burgundy", warmth=4), shoes=P("shoes", "Loafers", "brown"),
               outer=P("outer", "Raincoat", "navy", warmth=4))
    text = R.explain(o, {"occasion": "smart", "weather": "cool", "rain": True})
    assert text == "Burgundy sweater with neutrals. Navy raincoat for the rain."
    assert ";" not in text and "pop of color" not in text


def test_missing_messages():
    ctx = {"occasion": "formal", "weather": "cold", "rain": False}
    assert "none in the closet" in R.missing_message("shoes", ctx, [])
    assert "too dressy or too casual" in R.missing_message("shoes", ctx, ["formality"])
    assert "warm outer layer" in R.missing_message("outer", ctx, ["outer_not_warm"])


def test_style_notes_in_rules():
    ctx = {**CASUAL_MILD, "style": {"favorite": ["olive"], "avoid": ["red"], "formality": 4}}
    assert R.slot_problem(P("top", color="red"), "base", ctx) == "avoided_color"
    assert R.slot_problem(P("top", color="olive"), "base", ctx) is None
    # preference nudges the scoring target but never past the occasion's limits
    assert R.scoring_target(ctx) == 3
    assert R.scoring_target({**CASUAL_MILD, "style": {"formality": 1}}) == 1.5
    assert R.scoring_target(CASUAL_MILD) == 2
    plain = outfit(base=P("top", "T-shirt", "white"), bottom=P("bottom", "Jeans", "denim", warmth=3),
                   shoes=P("shoes", "Sneakers", "white"))
    fav = outfit(base=P("top", "T-shirt", "olive"), bottom=P("bottom", "Jeans", "denim", warmth=3),
                 shoes=P("shoes", "Sneakers", "white"))
    no_style = dict(CASUAL_MILD)
    assert R.score(fav, ctx) - R.score(plain, ctx) > R.score(fav, no_style) - R.score(plain, no_style)
    assert R.explain(fav, ctx).startswith("Uses your olive t-shirt, a color you like.")


def test_laundry_never_pair_and_ratings_rules():
    tee = P("top", "T-shirt", "white")
    jeans = P("bottom", "Jeans", "denim", warmth=3)
    shoes = P("shoes", "Sneakers", "white")
    o = outfit(base=tee, bottom=jeans, shoes=shoes)
    assert R.slot_problem({**tee, "laundry": "dirty"}, "base", CASUAL_MILD) == "dirty"
    never = {**CASUAL_MILD, "never_pair": {frozenset((tee["id"], jeans["id"]))}}
    assert "never_pair" in R.violations(o, never)
    assert "never_pair" in R.violations({"base": tee, "bottom": jeans}, never, partial=True)

    by_id = {p["id"]: p for p in (tee, jeans, shoes)}
    ids = frozenset(by_id)
    down = R.learn([(ids, -1)], by_id)
    assert "disliked" in R.violations(o, {**CASUAL_MILD, "learned": down})
    up = R.learn([(ids, 1)], by_id)
    assert R.score(o, {**CASUAL_MILD, "learned": up}) > R.score(o, CASUAL_MILD)
    # a liked pair helps other outfits with that pair, within the cap
    other = outfit(base=tee, bottom=jeans, shoes=P("shoes", "Loafers", "brown"))
    lots = R.learn([(ids, 1)] * 20, by_id)
    gain = R.score(other, {**CASUAL_MILD, "learned": lots}) - R.score(other, CASUAL_MILD)
    assert 0 < gain <= R.RATED_PAIR_CAP + R.RATED_COLOR_PAIR_CAP + 2 * R.RATED_ITEM_CAP
    assert "You liked the white t-shirt with the denim jeans before." in \
        R.explain(other, {**CASUAL_MILD, "learned": up})


def test_reasons_read_plainly():
    tee, jeans = P("top", "T-shirt", "white"), P("bottom", "Jeans", "denim", warmth=3)
    sneakers = P("shoes", "Sneakers", "white")
    cold = {"occasion": "casual", "weather": "cold", "rain": False}
    o = outfit(base=tee, bottom=jeans, shoes=sneakers, mid=P("mid", "Sweater", "grey", warmth=4),
               outer=P("outer", "Coat", "charcoal", warmth=5))
    assert R.explain(o, cold) == "All neutrals. Grey sweater and charcoal coat for the cold."
    hot = outfit(base=P("top", "T-shirt", "red", warmth=1), bottom=P("bottom", "Shorts", "navy", warmth=1),
                 shoes=sneakers)
    assert R.explain(hot, {**cold, "weather": "hot"}) == "Red t-shirt with neutrals. Light enough for the heat."
    work = outfit(base=P("top", "Shirt", "white", pattern="stripes", formality=4),
                  bottom=P("bottom", "Trousers", "navy", formality=4), shoes=P("shoes", "Loafers", "brown", formality=4))
    assert R.explain(work, {"occasion": "work", "weather": "warm", "rain": False}) == \
        "White shirt is the only pattern. Fine for the office."
    pair = outfit(base=P("top", "Blouse", "pink"), bottom=P("bottom", "Skirt", "light_blue"), shoes=sneakers)
    assert R.explain(pair, {"occasion": "casual", "weather": "warm", "rain": False}) == \
        "Light blue and pink go together."
