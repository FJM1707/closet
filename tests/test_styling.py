import json
import re

from closet.db import connect
from conftest import item_rows
from test_body import set_points, upload_body
from test_outfits import CLOSET, seed

ACCESSORY = [("accessory", "Bag", "black", "solid", 3, 0, "")]


def setup(auth, app, rows=CLOSET + ACCESSORY):
    ids = seed(auth, app, rows)
    upload_body(auth)
    set_points(auth)
    return ids


def post_json(auth, url, data):
    token = auth.csrf("/more")
    return auth.post(url, data=json.dumps(data), content_type="application/json",
                     headers={"X-CSRFToken": token})


def section(html, label):
    """HTML of one closet section by its label."""
    start = html.index(f'<h3 class="closet-label">{label} ')
    end = html.find('<h3 class="closet-label">', start + 10)
    return html[start:end if end != -1 else len(html)]


def test_closet_layout_groups_pieces(auth, app):
    setup(auth, app)
    html = auth.get("/dress").get_data(as_text=True)
    by_cat = {}
    for r in item_rows(app):
        by_cat.setdefault(r["category"], []).append(r["id"])
    rods = {"Tops": ["top"], "Layers": ["mid", "outer"], "Dresses": ["dress"], "Bottoms": ["bottom"]}
    for label, cats in rods.items():
        part = section(html, label)
        want = {i for c in cats for i in by_cat.get(c, [])}
        got = {int(x) for x in re.findall(r'data-id="(\d+)"', part)}
        assert got == want, label
        assert 'class="rod"' in part and part.count('class="hanger"') == len(want)
    acc = section(html, "Accessories")
    assert 'class="cubbies"' in acc and len(re.findall(r'data-id="\d+"', acc)) == 1
    shoes = section(html, "Shoes")
    assert 'class="shoe-shelf"' in shoes and len(re.findall(r'data-id="\d+"', shoes)) == len(by_cat["shoes"])
    assert 'id="style-me"' in html and 'id="save-look"' in html
    assert "/media/cutouts/" in html or "/media/thumbs/" in html  # real pieces, not placeholders


def test_dirty_pieces_marked_in_closet(auth, app):
    ids = setup(auth, app)
    conn = connect(app.config["DB_PATH"])
    conn.execute("UPDATE item SET laundry = 'dirty' WHERE id = ?", (ids[0],))
    conn.commit()
    html = auth.get("/dress").get_data(as_text=True)
    assert html.count("is-dirty") == 1 and "(in the laundry)" in html


def test_style_me_returns_valid_outfits_and_varies(auth, app):
    setup(auth, app)
    seen = []
    for _ in range(3):
        d = post_json(auth, "/dress/style-me", {"skip": seen}).get_json()
        assert d["ok"], d
        assert d["reason"] and d["context"].startswith("Casual, mild")
        assert frozenset(d["ids"]) not in {frozenset(s) for s in seen}
        seen.append(d["ids"])
        cats = [r["category"] for r in item_rows(app) if r["id"] in d["ids"]]
        assert "shoes" in cats and ("dress" in cats or {"top", "bottom"} <= set(cats))


def test_style_me_uses_todays_weather(auth, app):
    setup(auth, app)
    auth.post("/today/weather", data={"csrf_token": auth.csrf("/today/"), "weather": "cold", "rain": "0"})
    d = post_json(auth, "/dress/style-me", {}).get_json()
    assert d["context"].startswith("Casual, cold")
    cats = [r["category"] for r in item_rows(app) if r["id"] in d["ids"]]
    assert "outer" in cats


def test_style_me_explains_when_nothing_fits(auth, app):
    setup(auth, app, [r for r in CLOSET if r[0] != "shoes"])
    d = post_json(auth, "/dress/style-me", {}).get_json()
    assert not d["ok"] and "shoes" in d["message"]


def test_save_from_board(auth, app):
    setup(auth, app)
    rows = {(r["type"], r["color"]): r["id"] for r in item_rows(app)}
    tee, jeans, sneakers, bag = rows[("T-shirt", "white")], rows[("Jeans", "denim")], \
        rows[("Sneakers", "white")], rows[("Bag", "black")]
    d = post_json(auth, "/dress/save", {"ids": [jeans]}).get_json()
    assert not d["ok"] and "top or a dress" in d["message"]
    d = post_json(auth, "/dress/save", {"ids": [tee, sneakers]}).get_json()
    assert not d["ok"] and "bottom" in d["message"]
    d = post_json(auth, "/dress/save", {"ids": [tee, jeans]}).get_json()
    assert not d["ok"] and "shoes" in d["message"]
    d = post_json(auth, "/dress/save", {"ids": [tee, jeans, sneakers, bag]}).get_json()
    assert d["ok"] and d["url"].endswith("/outfits/saved")
    conn = connect(app.config["DB_PATH"])
    slots = dict(conn.execute("SELECT slot, item_id FROM outfit_item").fetchall())
    assert slots == {"base": tee, "bottom": jeans, "shoes": sneakers}
    # saving the same look again doesn't duplicate it
    post_json(auth, "/dress/save", {"ids": [tee, jeans, sneakers]})
    assert conn.execute("SELECT COUNT(*) FROM outfit").fetchone()[0] == 1


def test_save_and_style_need_csrf_and_own_items(auth, app):
    ids = setup(auth, app)
    r = auth.post("/dress/save", data=json.dumps({"ids": ids}), content_type="application/json")
    assert r.status_code == 400  # no CSRF token
    from test_profiles import new_profile
    new_profile(auth, "Sam")
    d = post_json(auth, "/dress/save", {"ids": ids}).get_json()
    assert not d["ok"]  # someone else's clothes are ignored
