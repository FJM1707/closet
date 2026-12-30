import re
from datetime import date, timedelta

from closet import rules as R
from closet.db import connect
from conftest import item_rows
from test_outfits import CLOSET, draft, resolved, seed, suggest
from test_profiles import new_profile, use


def tap_weather(auth, weather="mild", rain="0"):
    return auth.post("/today/weather", data={"csrf_token": auth.csrf("/today/"),
                                             "weather": weather, "rain": rain})


def today_ids(auth):
    html = auth.get("/today/").get_data(as_text=True)
    m = re.search(r'name="ids" value="([0-9,]+)"', html)
    return (frozenset(int(x) for x in m.group(1).split(",")) if m else None), html


def slots_from(html):
    form = html.split('action="/today/wear"')[1].split("</form>")[0]
    return dict(re.findall(r'name="(base|bottom|mid|outer|shoes)" value="(\d+)"', form))


def db(app):
    return connect(app.config["DB_PATH"])


def test_today_asks_for_weather_then_suggests(auth, app):
    seed(auth, app)
    ids, html = today_ids(auth)
    assert ids is None and "Tap today&#39;s weather" in html or "Tap today's weather" in html
    tap_weather(auth, "cool", "1")
    ids, html = today_ids(auth)
    assert ids and "Wear it" in html and "Show another" in html
    assert 'class="tap on" name="weather" value="cool"' in html
    assert "41–54°F" in html and "°C" not in html
    conn = db(app)
    assert conn.execute("SELECT weather, rain FROM day_weather").fetchone()[:] == ("cool", 1)


def test_show_another_and_occasion(auth, app):
    seed(auth, app)
    tap_weather(auth, "mild")
    seen = []
    for _ in range(4):
        ids, html = today_ids(auth)
        assert ids not in seen
        seen.append(ids)
        auth.post("/today/another", data={"csrf_token": auth.csrf("/today/"), "ids": ",".join(map(str, ids))})
    auth.post("/today/occasion", data={"csrf_token": auth.csrf("/today/"), "occasion": "work"})
    ids, html = today_ids(auth)
    by_id = {r["id"]: r for r in item_rows(app)}
    assert all(abs(R.formality(by_id[i]) - 4) <= 2 for i in ids)


def test_wear_asks_about_laundry_and_skips_dirty(auth, app):
    seed(auth, app)
    tap_weather(auth, "mild")
    ids, html = today_ids(auth)
    slots = slots_from(html)
    r = auth.post("/today/wear", data={"csrf_token": auth.csrf("/today/"), **slots})
    assert "/laundry/after/" in r.headers["Location"]
    page = auth.get(r.headers["Location"]).get_data(as_text=True)
    assert "Which pieces go to the laundry?" in page
    # base is ticked by default
    assert re.search(rf'name="item" value="{slots["base"]}" checked', page)
    wash = [slots["base"], slots["shoes"]]
    r = auth.post(r.headers["Location"], data={"csrf_token": auth.csrf("/today/"), "item": wash,
                                                "next": "/today/"})
    assert r.headers["Location"].endswith("/today/")
    dirty = {r["id"] for r in item_rows(app) if r["laundry"] == "dirty"}
    assert dirty == {int(x) for x in wash}
    conn = db(app)
    assert conn.execute("SELECT COUNT(*) FROM wear_log").fetchone()[0] == len(ids)
    # dirty pieces are skipped everywhere
    for _ in range(5):
        new_ids, _ = today_ids(auth)
        assert not (new_ids & dirty)
        auth.post("/today/another", data={"csrf_token": auth.csrf("/today/"), "ids": ",".join(map(str, new_ids))})
    for _ in range(4):
        suggest(auth)
        for o in resolved(app, draft(auth)):
            assert not any(p["id"] in dirty for p in R.pieces(o))
    # laundry page and closet filter
    html = auth.get("/laundry/").get_data(as_text=True)
    assert html.count('class="tile"') == 2
    assert "In laundry" in auth.get("/").get_data(as_text=True)
    assert auth.get("/?c=dirty").get_data(as_text=True).count('class="tile"') == 2
    auth.post("/laundry/clean", data={"csrf_token": auth.csrf("/laundry/"), "all": "1"})
    assert not any(r["laundry"] == "dirty" for r in item_rows(app))


def test_wear_rejects_other_peoples_items(auth, app):
    ids = seed(auth, app)
    sam = new_profile(auth, "Sam")
    r = auth.post("/today/wear", data={"csrf_token": auth.csrf("/today/"), "base": ids[0], "shoes": ids[8]})
    assert r.status_code == 400


def test_item_laundry_toggle_and_missing_message(auth, app):
    seed(auth, app)
    shoes = [r["id"] for r in item_rows(app) if r["category"] == "shoes"]
    for s in shoes:
        auth.post(f"/items/{s}/laundry", data={"csrf_token": auth.csrf(f"/items/{s}")})
    assert all(r["laundry"] == "dirty" for r in item_rows(app) if r["category"] == "shoes")
    suggest(auth)
    assert "in the laundry" in " ".join(draft(auth)["notes"])
    auth.post(f"/items/{shoes[0]}/laundry", data={"csrf_token": auth.csrf(f"/items/{shoes[0]}")})
    assert [r["laundry"] for r in item_rows(app) if r["id"] == shoes[0]] == ["clean"]


def test_never_pair(auth, app):
    seed(auth, app)
    by = {(r["type"], r["color"]): r["id"] for r in item_rows(app)}
    a, b = by[("T-shirt", "white")], by[("Jeans", "denim")]
    page = auth.get(f"/never-pair/new?ids={a},{b},{by[('Sneakers', 'white')]}").get_data(as_text=True)
    assert page.count('name="item"') == 3
    t = auth.csrf("/more")
    r = auth.post("/never-pair/new", data={"csrf_token": t, "item": [str(a)]}, follow_redirects=True)
    assert "exactly two" in r.get_data(as_text=True)
    auth.post("/never-pair/new", data={"csrf_token": t, "item": [str(b), str(a)], "next": "/outfits/"})
    assert "T-shirt and Jeans" in auth.get("/never-pair/").get_data(as_text=True)
    for _ in range(8):
        suggest(auth, "casual", "warm")
        for o in resolved(app, draft(auth)):
            ids = {p["id"] for p in R.pieces(o)}
            assert not {a, b} <= ids
    auth.post("/never-pair/remove", data={"csrf_token": t, "a": a, "b": b})
    assert "No pairs yet" in auth.get("/never-pair/").get_data(as_text=True)


def test_thumbs_down_never_again_and_thumbs_up_learns(auth, app):
    seed(auth, app)
    suggest(auth, "casual", "mild")
    o = resolved(app, draft(auth))[0]
    ids = sorted(p["id"] for p in R.pieces(o))
    t = auth.csrf("/outfits/")
    auth.post("/rate", data={"csrf_token": t, "ids": ",".join(map(str, ids)), "value": "-1", "next": "/outfits/"})
    for _ in range(10):
        suggest(auth, "casual", "mild")
        assert frozenset(ids) not in {frozenset(p["id"] for p in R.pieces(x)) for x in resolved(app, draft(auth))}
    # clearing the rating allows it again
    auth.post("/rate", data={"csrf_token": t, "ids": ",".join(map(str, ids)), "value": "0"})
    assert db(app).execute("SELECT COUNT(*) FROM rating").fetchone()[0] == 0

    # thumbs up on outfits pairing navy shorts and white sneakers raises that pair
    by = {(r["type"], r["color"]): r["id"] for r in item_rows(app)}
    pair = {by[("Shorts", "navy")], by[("Sneakers", "white")]}

    def count_pair():
        n = 0
        for _ in range(10):
            suggest(auth, "casual", "warm")
            n += sum(1 for x in resolved(app, draft(auth)) if pair <= {p["id"] for p in R.pieces(x)})
        return n
    before = count_pair()
    for top in (by[("T-shirt", "white")], by[("T-shirt", "black")]):
        auth.post("/rate", data={"csrf_token": t, "value": "1",
                                 "ids": ",".join(map(str, sorted(pair | {top})))})
    after = count_pair()
    assert after >= before and after > 0
    html = auth.get("/outfits/").get_data(as_text=True)
    assert "You liked the" in html
    # ratings are per person and ignore other people's items
    sam = new_profile(auth, "Sam")
    auth.post("/rate", data={"csrf_token": t, "ids": ",".join(map(str, ids)), "value": "1"})
    assert db(app).execute("SELECT COUNT(*) FROM rating WHERE profile_id = ?", (sam,)).fetchone()[0] == 0


def test_calendar_plan_and_worn(auth, app):
    seed(auth, app)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    t = auth.csrf("/outfits/")
    # plan through suggestions
    auth.post(f"/calendar/{tomorrow}/suggest", data={"csrf_token": t})
    suggest(auth)
    html = auth.get("/outfits/").get_data(as_text=True)
    assert "Plan for" in html
    r = auth.post("/outfits/1/plan", data={"csrf_token": t})
    assert r.headers["Location"].endswith(f"/calendar/{tomorrow}")
    conn = db(app)
    plan = conn.execute("SELECT day, outfit_id FROM plan").fetchone()
    assert plan["day"] == tomorrow
    page = auth.get(f"/calendar/{tomorrow}").get_data(as_text=True)
    assert "Remove plan" in page and "Plan this" in page or "Planned" in page
    month = auth.get("/calendar/?m=" + tomorrow[:7]).get_data(as_text=True)
    assert 'title="Planned"' in month
    # plan another saved outfit, then remove
    auth.post("/outfits/0/save", data={"csrf_token": t})
    other = draft(auth)["outfits"][0]["saved_id"]
    auth.post(f"/calendar/{tomorrow}/plan", data={"csrf_token": t, "outfit_id": other})
    assert conn.execute("SELECT outfit_id FROM plan").fetchone()[0] == other
    auth.post(f"/calendar/{tomorrow}/unplan", data={"csrf_token": t})
    assert conn.execute("SELECT COUNT(*) FROM plan").fetchone()[0] == 0
    # worn shows up on today's calendar day
    auth.post("/outfits/0/worn", data={"csrf_token": t})
    today = date.today().isoformat()
    assert 'title="Worn"' in auth.get("/calendar/").get_data(as_text=True)
    assert "Worn" in auth.get(f"/calendar/{today}").get_data(as_text=True)
    assert auth.get("/calendar/not-a-day").status_code == 404
    # someone else's outfit can't be planned
    sam = new_profile(auth, "Sam")
    assert auth.post(f"/calendar/{tomorrow}/plan", data={"csrf_token": t, "outfit_id": other}).status_code == 404


def test_planned_outfit_shows_on_today(auth, app):
    seed(auth, app)
    t = auth.csrf("/outfits/")
    suggest(auth)
    auth.post("/outfits/2/save", data={"csrf_token": t})
    oid = draft(auth)["outfits"][2]["saved_id"]
    planned_ids = frozenset(draft(auth)["outfits"][2]["slots"][s] for s in R.SLOTS
                            if draft(auth)["outfits"][2]["slots"][s])
    auth.post(f"/calendar/{date.today().isoformat()}/plan", data={"csrf_token": t, "outfit_id": oid})
    ids, html = today_ids(auth)  # shows even before the weather is tapped
    assert "Planned for today" in html and ids == planned_ids
    auth.post("/today/another", data={"csrf_token": t, "ids": "", "planned": "1"})
    tap_weather(auth, "mild")
    ids, html = today_ids(auth)
    assert "Planned for today" not in html


def test_weather_is_shared_and_today_per_profile(auth, app):
    seed(auth, app)
    tap_weather(auth, "hot")
    sam = new_profile(auth, "Sam")
    html = auth.get("/today/").get_data(as_text=True)
    assert 'class="tap on" name="weather" value="hot"' in html
    assert "Add some" in html  # Sam's closet is empty


def test_safe_next(auth, app):
    seed(auth, app)
    t = auth.csrf("/more")
    for bad in ("https://evil.example/", "//evil.example/", "/\\evil"):
        r = auth.post("/laundry/clean", data={"csrf_token": t, "all": "1", "next": bad})
        assert r.headers["Location"].endswith("/laundry/")


def test_profile_delete_clears_feedback(auth, app):
    sam = new_profile(auth, "Sam")
    seed(auth, app, CLOSET[:9])
    suggest(auth)
    t = auth.csrf("/outfits/")
    ids = ",".join(str(i) for i in draft(auth)["outfits"][0]["slots"].values() if i)
    auth.post("/rate", data={"csrf_token": t, "ids": ids, "value": "1"})
    a, b = ids.split(",")[:2]
    auth.post("/never-pair/new", data={"csrf_token": t, "item": [a, b]})
    auth.post("/outfits/0/save", data={"csrf_token": t})
    auth.post(f"/calendar/{date.today().isoformat()}/plan",
              data={"csrf_token": t, "outfit_id": draft(auth)["outfits"][0]["saved_id"]})
    use(auth, 1)
    auth.post(f"/profiles/{sam}/delete", data={"csrf_token": t, "confirm": "yes"})
    conn = db(app)
    for table in ("rating", "never_pair", "plan"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
