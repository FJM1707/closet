import json

import pytest
from PIL import Image, ImageDraw

from closet import analyze, attributes as A, worker
from closet.db import connect
from conftest import BASE_DIR, item_rows, jpeg, upload
from test_worker import run

CLIP_DIR = BASE_DIR / "models" / "clip"


def shirt_mask(img):
    """Fake background removal: keep pixels that differ from the light background."""
    rgba = img.convert("RGBA")
    px = img.convert("RGB").load()
    m = Image.new("L", img.size, 0)
    mp = m.load()
    for y in range(img.height):
        for x in range(img.width):
            r, g, b = px[x, y]
            mp[x, y] = 255 if (r + g + b) < 600 else 0
    rgba.putalpha(m)
    return rgba


def shirt_jpeg(color, size=(500, 500)):
    import io
    img = Image.new("RGB", size, (240, 238, 232))
    ImageDraw.Draw(img).rectangle((120, 80, 380, 450), fill=color)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    return buf.getvalue()


class FakeClassifier:
    def available(self):
        return True

    def suggest(self, img):
        return {"by_category": {c: [names[0], 0.9] for c, names in A.TYPE_NAMES.items()},
                "best": ["Jeans", "bottom", 0.8]}


def analyze_all(app, classifier):
    while worker.analyze_one(app.config["DB_PATH"], app.config["MEDIA_DIR"], classifier):
        pass


@pytest.mark.parametrize("rgb,expected", [
    ((30, 40, 78), "navy"), ((190, 30, 40), "red"), ((20, 20, 22), "black"),
    ((246, 246, 243), "white"), ((150, 150, 150), "grey"), ((80, 106, 140), "denim"),
    ((45, 122, 60), "green"), ((236, 160, 180), "pink"),
])
def test_nearest_color(rgb, expected):
    assert analyze.nearest_color(rgb) == expected


def test_color_detected_from_cutout_not_background(auth, app):
    upload(auth, [("navy.jpg", shirt_jpeg((32, 42, 80)))], "top")
    run(app, shirt_mask)
    analyze_all(app, None)  # no type model installed
    item = item_rows(app)[0]
    assert item["analysis_status"] == "done"
    assert item["color_suggested"] == "navy"
    assert item["type_suggestions"] is None


def test_color_when_background_removal_failed(auth, app):
    upload(auth, [("red.jpg", shirt_jpeg((190, 30, 38)))], "top")

    def boom(img):
        raise RuntimeError

    run(app, boom)
    analyze_all(app, None)
    assert item_rows(app)[0]["color_suggested"] == "red"  # centre of the photo


def test_analysis_waits_for_background_removal(auth, app):
    upload(auth, [("a.jpg", jpeg())], "top")
    assert worker.analyze_one(app.config["DB_PATH"], app.config["MEDIA_DIR"], None) is False


def test_suggestions_preselected_and_confirm(auth, app):
    upload(auth, [("navy.jpg", shirt_jpeg((32, 42, 80)))], "top")
    run(app, shirt_mask)
    analyze_all(app, FakeClassifier())
    item = item_rows(app)[0]
    html = auth.get(f"/items/{item['id']}").get_data(as_text=True)
    assert 'name="type_top" value="T-shirt" checked' in html
    assert 'name="color" value="navy" checked' in html
    assert 'name="layer" value="base" checked' in html
    assert 'name="formality" value="2" checked' in html  # T-shirt default
    assert "looks like t-shirt" in html.lower()
    assert "may be a jeans" in html.lower()  # best guess is another category
    assert "Needs details" in auth.get("/").get_data(as_text=True)

    t = auth.csrf(f"/items/{item['id']}")
    auth.post(f"/items/{item['id']}", data={
        "csrf_token": t, "category": "top", "type_top": "Shirt", "color": "light_blue",
        "pattern": "stripes", "formality": "3", "warmth": "2", "layer": ["base", "mid"]})
    item = item_rows(app)[0]
    assert (item["type"], item["color"], item["pattern"], item["formality"], item["warmth"]) == \
        ("Shirt", "light_blue", "stripes", 3, 2)
    assert (item["wear_base"], item["wear_mid"], item["wear_outer"]) == (1, 1, 0)
    assert item["details_confirmed"] == 1
    assert "Needs details" not in auth.get("/").get_data(as_text=True)


def test_details_validation(auth, app):
    upload(auth, [("a.jpg", jpeg())], "top")
    item = item_rows(app)[0]
    t = auth.csrf(f"/items/{item['id']}")
    # a layerable piece needs at least one layer
    page = auth.post(f"/items/{item['id']}", data={"csrf_token": t, "category": "outer"},
                     follow_redirects=True).get_data(as_text=True)
    assert "at least one place" in page
    assert item_rows(app)[0]["category"] == "top"
    # bad values are dropped; a type from another category is ignored; bottoms have no layers
    auth.post(f"/items/{item['id']}", data={
        "csrf_token": t, "category": "bottom", "type_bottom": "Blazer", "color": "plaid",
        "pattern": "zigzag", "formality": "9", "warmth": "x", "layer": "outer"})
    item = item_rows(app)[0]
    assert (item["category"], item["type"], item["color"], item["pattern"]) == ("bottom", "", "", "")
    assert (item["formality"], item["warmth"], item["wear_outer"]) == (0, 0, 0)


def test_review_flow(auth, app):
    upload(auth, [("a.jpg", jpeg()), ("b.jpg", jpeg()), ("c.jpg", jpeg())], "shoes")
    ids = [r["id"] for r in item_rows(app)]
    r = auth.get("/items/review")
    assert r.headers["Location"].endswith(f"/items/{ids[0]}")
    t = auth.csrf(f"/items/{ids[0]}")
    r = auth.post(f"/items/{ids[0]}", data={"csrf_token": t, "category": "shoes", "then": "next"})
    assert r.headers["Location"].endswith(f"/items/{ids[1]}")
    for i in ids[1:]:
        auth.post(f"/items/{i}", data={"csrf_token": t, "category": "shoes", "then": "next"})
    assert auth.get("/items/review").headers["Location"].endswith("/")
    assert "Review details" not in auth.get("/").get_data(as_text=True)


def test_default_layers_on_upload(auth, app):
    for cat in ("top", "mid", "outer", "dress", "bottom"):
        upload(auth, [("a.jpg", jpeg())], cat)
    got = {r["category"]: (r["wear_base"], r["wear_mid"], r["wear_outer"]) for r in item_rows(app)}
    assert got == {"top": (1, 0, 0), "mid": (0, 1, 0), "outer": (0, 0, 1),
                   "dress": (1, 0, 0), "bottom": (0, 0, 0)}


def test_retry_requeues_analysis(auth, app):
    upload(auth, [("a.jpg", shirt_jpeg((32, 42, 80)))], "top")
    run(app, shirt_mask)
    analyze_all(app, None)
    item = item_rows(app)[0]
    t = auth.csrf(f"/items/{item['id']}")
    auth.post(f"/items/{item['id']}/retry", data={"csrf_token": t})
    assert item_rows(app)[0]["analysis_status"] == "pending"


def test_palette_css(auth):
    css = auth.get("/palette.css").get_data(as_text=True)
    assert ".sw-navy{background:rgb(30, 40, 75)}" in css


@pytest.mark.skipif(not analyze.TypeClassifier(CLIP_DIR).available(), reason="CLIP not downloaded")
def test_real_clip_returns_valid_types(tmp_path):
    c = analyze.TypeClassifier(CLIP_DIR)
    img = Image.new("RGB", (400, 500), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.polygon([(130, 40), (270, 40), (300, 480), (215, 480), (200, 150), (185, 480), (100, 480)],
              fill=(70, 100, 150))  # jeans-ish silhouette
    out = c.suggest(img)
    for cat, (t, p) in out["by_category"].items():
        assert t in A.TYPE_NAMES[cat] and 0 < p <= 1
    assert out["best"][1] in A.TYPE_NAMES
    print("CLIP best guess for jeans shape:", out["best"], out["by_category"]["bottom"])
