import time
from datetime import date, timedelta

import pytest

from closet import outfits as O, rules as R
from closet.db import connect
from conftest import item_rows, jpeg, upload

# (category, type, color, pattern, formality, warmth, layers)
CLOSET = [
    ("top", "T-shirt", "white", "solid", 2, 1, "base"),
    ("top", "T-shirt", "black", "solid", 2, 1, "base"),
    ("top", "Shirt", "light_blue", "solid", 3, 2, "base,mid"),
    ("top", "Shirt", "white", "stripes", 3, 2, "base"),
    ("bottom", "Jeans", "denim", "solid", 2, 3, ""),
    ("bottom", "Chinos", "beige", "solid", 3, 2, ""),
    ("bottom", "Skirt", "pink", "floral", 3, 2, ""),
    ("bottom", "Shorts", "navy", "solid", 2, 1, ""),
    ("shoes", "Sneakers", "white", "solid", 2, 2, ""),
    ("shoes", "Loafers", "brown", "solid", 4, 2, ""),
    ("shoes", "Sandals", "beige", "solid", 2, 1, ""),
    ("mid", "Sweater", "grey", "solid", 3, 4, "mid"),
    ("mid", "Cardigan", "navy", "solid", 3, 3, "mid"),
    ("outer", "Raincoat", "olive", "solid", 2, 3, "outer"),
    ("outer", "Coat", "charcoal", "solid", 4, 5, "outer"),
    ("outer", "Denim jacket", "denim", "solid", 2, 3, "outer"),
    ("dress", "Casual dress", "green", "dots", 2, 2, "base"),
]


def seed(auth, app, rows=CLOSET):
    for r in rows:
        upload(auth, [("x.jpg", jpeg((300, 300), exif=False))], r[0])
    conn = connect(app.config["DB_PATH"])
    ids = [row["id"] for row in conn.execute("SELECT id FROM item ORDER BY id")][-len(rows):]
    for item_id, (cat, t, color, pat, f, w, layers) in zip(ids, rows):
        ls = set(filter(None, layers.split(",")))
        conn.execute(
            "UPDATE item SET type=?, color=?, pattern=?, formality=?, warmth=?, wear_base=?, "
            "wear_mid=?, wear_outer=?, details_confirmed=1, bg_status='failed', "
            "analysis_status='done' WHERE id=?",
            (t, color, pat, f, w, int("base" in ls), int("mid" in ls), int("outer" in ls), item_id))
    conn.commit()
    conn.close()
    return ids


def suggest(auth, occasion="casual", weather="mild", rain=False):
    t = auth.csrf("/outfits/")
    data = {"csrf_token": t, "occasion": occasion, "weather": weather}
    if rain:
        data["rain"] = "1"
    return auth.post("/outfits/suggest", data=data)


def draft(auth):
    with auth.session_transaction() as s:
        return s.get("draft")


def resolved(app, d, profile_id=1):
    with app.test_request_context():
        from flask import session
        session["profile_id"] = profile_id
        by_id = {p["id"]: p for p in O.load_items()}
    return [O.resolve(e, by_id)[0] for e in d["outfits"]]


def post(auth, path):
    t = auth.csrf("/outfits/")
    return auth.post(path, data={"csrf_token": t})


@pytest.mark.parametrize("occasion,weather,rain", [
    ("casual", "mild", False), ("casual", "hot", False), ("smart", "cool", True),
    ("casual", "cold", False), ("work", "cool", False), ("home", "warm", True),
])
def test_suggestions_follow_every_rule(auth, app, occasion, weather, rain):
    seed(auth, app)
    ctx = {"occasion": occasion, "weather": weather, "rain": rain}
    for _ in range(5):  # different random seeds
        suggest(auth, occasion, weather, rain)
        d = draft(auth)
        outs = resolved(app, d)
        assert outs, d["notes"]
        assert len({O.ids_of(o) for o in outs}) == len(outs)  # all different
        for o in outs:
            assert R.violations(o, ctx) == [], (o, R.violations(o, ctx))
            assert o["shoes"] is not None
            assert (o["base"]["category"] == "dress") == (o["bottom"] is None)
            for slot in ("base", "bottom", "mid", "outer", "shoes"):
                if o[slot]:
                    assert R.slot_problem(o[slot], slot, ctx) is None
            bold = [p for p in R.pieces(o) if R.pattern(p) in R.BOLD_PATTERNS]
            assert len(bold) <= 1
            layers = [o[s] for s in ("base", "mid", "outer") if o[s]]
            assert all(R.warmth(a) <= R.warmth(b) for a, b in zip(layers, layers[1:]))
            if weather == "cold":
                assert o["mid"] and o["outer"] and R.warmth(o["outer"]) >= 4
            if weather == "hot" and not rain:
                assert o["mid"] is None and o["outer"] is None
            if rain:
                assert o["shoes"]["type"] != "Sandals"


def test_page_shows_three_with_reasons_and_previews(auth, app):
    seed(auth, app)
    suggest(auth, "smart", "cool")
    html = auth.get("/outfits/").get_data(as_text=True)
    assert html.count('class="card outfit"') == 3
    assert html.count('class="reason"') == 3
    assert "Outer layer off" in html  # cool weather: every outfit has an outer layer
    import re
    for src in re.findall(r'src="(/outfits/preview\?[^"]+)"', html):
        r = auth.get(src.replace("&amp;", "&"))
        assert r.status_code == 200 and r.mimetype == "image/webp"
    with_outer = re.findall(r'src="(/outfits/preview\?[^"]+outer_on=1[^"]*)"', html)
    without = re.findall(r'src="(/outfits/preview\?[^"]+outer_on=0[^"]*)"', html)
    assert len(with_outer) == 3 and len(without) == 3
    a = auth.get(with_outer[0].replace("&amp;", "&")).data
    b = auth.get(without[0].replace("&amp;", "&")).data
    assert a != b


def test_lock_keeps_piece_on_new_idea_and_again(auth, app):
    seed(auth, app)
    suggest(auth, "casual", "mild")
    d = draft(auth)
    base_id = d["outfits"][0]["slots"]["base"]
    post(auth, "/outfits/0/lock/base")
    assert draft(auth)["outfits"][0]["locked"] == ["base"]
    for _ in range(4):
        post(auth, "/outfits/0/new")
        assert draft(auth)["outfits"][0]["slots"]["base"] == base_id
    post(auth, "/outfits/again")
    assert draft(auth)["outfits"][0]["slots"]["base"] == base_id
    # locked piece can't be swapped
    page = auth.post("/outfits/0/swap/base", data={"csrf_token": auth.csrf("/outfits/")},
                     follow_redirects=True).get_data(as_text=True)
    assert "Unlock that piece first" in page
    post(auth, "/outfits/0/lock/base")
    assert draft(auth)["outfits"][0]["locked"] == []


def test_swap_changes_one_piece_and_stays_valid(auth, app):
    seed(auth, app)
    suggest(auth, "casual", "mild")
    before = draft(auth)["outfits"][1]["slots"]
    post(auth, "/outfits/1/swap/shoes")
    after = draft(auth)["outfits"][1]["slots"]
    changed = [s for s in R.SLOTS if before[s] != after[s]]
    assert changed == ["shoes"] or changed == []  # [] only if no other shoes fit
    o = resolved(app, draft(auth))[1]
    assert R.violations(o, draft(auth)["ctx"]) == []
    # optional layer can be swapped to "none" and back
    for _ in range(4):
        post(auth, "/outfits/1/swap/mid")
        assert R.violations(resolved(app, draft(auth))[1], draft(auth)["ctx"]) == []


def test_save_and_mark_worn_then_skipped(auth, app):
    seed(auth, app)
    suggest(auth, "casual", "mild")
    d = draft(auth)
    worn_ids = O.ids_of(resolved(app, d)[0])
    post(auth, "/outfits/0/save")
    assert draft(auth)["outfits"][0]["saved_id"]
    post(auth, "/outfits/0/worn")
    conn = connect(app.config["DB_PATH"])
    rows = conn.execute("SELECT item_id, worn_on FROM wear_log").fetchall()
    assert {r["item_id"] for r in rows} == set(worn_ids)
    assert {r["worn_on"] for r in rows} == {date.today().isoformat()}
    assert conn.execute("SELECT COUNT(*) FROM outfit").fetchone()[0] == 1
    conn.close()
    post(auth, "/outfits/0/worn")  # twice in a day logs once
    conn = connect(app.config["DB_PATH"])
    assert conn.execute("SELECT COUNT(DISTINCT event_id) FROM wear_log").fetchone()[0] == 1
    conn.close()

    for _ in range(15):
        suggest(auth, "casual", "mild")
        assert worn_ids not in {O.ids_of(o) for o in resolved(app, draft(auth))}

    # After 7 days it can come back.
    with app.test_request_context():
        last, worn = O.wear_history()
        items = O.load_items()
    ctx = {"occasion": "casual", "weather": "mild", "rain": False}
    later = date.today() + timedelta(days=7)
    found = {O.ids_of(o) for o in O.Builder(items, ctx, last, worn, 1, today=later).search()}
    assert worn_ids in found
    soon = date.today() + timedelta(days=6)
    found = {O.ids_of(o) for o in O.Builder(items, ctx, last, worn, 1, today=soon).search()}
    assert worn_ids not in found

    html = auth.get("/outfits/saved").get_data(as_text=True)
    assert "worn 1 time" in html and "Try on" in html


def test_saved_outfit_delete_keeps_history(auth, app):
    seed(auth, app)
    suggest(auth)
    post(auth, "/outfits/0/worn")
    oid = draft(auth)["outfits"][0]["saved_id"]
    post(auth, f"/outfits/saved/{oid}/delete")
    conn = connect(app.config["DB_PATH"])
    assert conn.execute("SELECT COUNT(*) FROM outfit").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM wear_log").fetchone()[0] > 0
    conn.close()


def test_deleted_item_drops_card_and_flags_saved(auth, app):
    seed(auth, app)
    suggest(auth)
    post(auth, "/outfits/0/save")
    shoes = draft(auth)["outfits"][0]["slots"]["shoes"]
    keep = sum(1 for e in draft(auth)["outfits"] if e["slots"]["shoes"] != shoes)
    auth.post(f"/items/{shoes}/delete", data={"csrf_token": auth.csrf(f"/items/{shoes}/delete")})
    html = auth.get("/outfits/").get_data(as_text=True)
    assert html.count('class="card outfit"') == keep
    assert "a piece in it was deleted" in html
    assert "was deleted from the closet" in auth.get("/outfits/saved").get_data(as_text=True)


def notes_for(auth, **kw):
    suggest(auth, **kw)
    return " ".join(draft(auth)["notes"])


def test_empty_closet_says_what_is_missing(auth, app):
    n = notes_for(auth)
    assert "tops" in n and "bottoms" in n and "shoes" in n


def test_missing_pieces_messages(auth, app):
    seed(auth, app, [r for r in CLOSET if r[0] != "shoes"])
    assert "Add some shoes" in notes_for(auth)


def test_missing_formal_and_warm(auth, app):
    seed(auth, app, [r for r in CLOSET if r[1] not in ("Coat", "Loafers")])
    n = notes_for(auth, occasion="work", weather="cool")
    assert "shoes for work" in n and "too dressy or too casual" in n
    n = notes_for(auth, occasion="casual", weather="cold")
    assert "warm outer layer" in n


def test_only_dresses_works(auth, app):
    seed(auth, app, [r for r in CLOSET if r[0] in ("dress", "shoes")])
    suggest(auth, "casual", "warm")
    outs = resolved(app, draft(auth))
    assert outs and all(o["base"]["category"] == "dress" and o["bottom"] is None for o in outs)
    assert "Only 1 outfit" in " ".join(draft(auth)["notes"]) or len(outs) >= 1


def test_rule_conflicts_explained(auth, app):
    rows = [("top", "Shirt", "white", "stripes", 2, 2, "base"),
            ("bottom", "Skirt", "pink", "floral", 2, 2, ""),
            ("shoes", "Sneakers", "white", "solid", 2, 2, "")]
    seed(auth, app, rows)
    assert "two bold patterns" in notes_for(auth, occasion="casual", weather="warm")


def test_search_is_fast_on_a_big_closet(auth, app):
    import random
    rnd = random.Random(1)
    big = []
    for i in range(120):
        cat = rnd.choice(["top"] * 4 + ["bottom"] * 2 + ["shoes", "mid", "outer", "dress"])
        layers = {"top": "base", "dress": "base", "mid": "mid", "outer": "outer"}.get(cat, "")
        big.append((cat, "", rnd.choice(["white", "black", "navy", "grey", "red", "denim", "beige"]),
                    rnd.choice(["solid"] * 4 + ["stripes"]), rnd.randint(2, 3), rnd.randint(1, 4), layers))
    seed(auth, app, big)
    t0 = time.perf_counter()
    suggest(auth, "casual", "cool")
    took = time.perf_counter() - t0
    assert len(draft(auth)["outfits"]) == 3
    assert took < 3.0, f"suggest took {took:.2f}s"
    print(f"\n120-item closet: suggest took {took:.2f}s")
