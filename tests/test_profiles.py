import io
import sqlite3
from statistics import mean

from closet import backup, db as dbmod, rules as R
from closet.db import connect
from conftest import PASSWORD, item_rows, jpeg, upload
from test_outfits import CLOSET, draft, resolved, seed, suggest


def new_profile(auth, name, favorite=(), avoid=(), formality="0"):
    t = auth.csrf("/profiles/new")
    r = auth.post("/profiles/new", data={"csrf_token": t, "name": name, "favorite": list(favorite),
                                         "avoid": list(avoid), "formality": formality})
    assert r.status_code == 302, r.get_data(as_text=True)
    conn = connect(auth.application.config["DB_PATH"])
    pid = conn.execute("SELECT id FROM profile WHERE name = ?", (name,)).fetchone()["id"]
    conn.close()
    return pid


def use(auth, pid):
    t = auth.csrf("/profiles/")
    auth.post(f"/profiles/{pid}/use", data={"csrf_token": t})


def edit_notes(auth, pid, name, favorite=(), avoid=(), formality="0"):
    t = auth.csrf(f"/profiles/{pid}/edit")
    return auth.post(f"/profiles/{pid}/edit", data={
        "csrf_token": t, "name": name, "favorite": list(favorite), "avoid": list(avoid),
        "formality": formality}, follow_redirects=True)


def test_existing_closet_is_first_profile(tmp_path):
    """Upgrading a v4 database keeps every item on profile 1."""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    for i, m in enumerate(dbmod.MIGRATIONS[:4], start=1):
        conn.executescript("BEGIN;" + m + f"\nINSERT OR REPLACE INTO app_meta VALUES "
                           f"('schema_version','{i}'); COMMIT;")
    conn.execute("INSERT INTO item (category, image_id, width, height) VALUES ('top', ?, 1, 1)",
                 ("b" * 32,))
    conn.commit()
    conn.close()
    dbmod.init_db(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    assert [dict(r) for r in conn.execute("SELECT id, name FROM profile")] == [{"id": 1, "name": "Default"}]
    assert conn.execute("SELECT profile_id FROM item").fetchone()[0] == 1
    p = conn.execute("SELECT * FROM profile").fetchone()
    assert (p["favorite_colors"], p["avoid_colors"], p["preferred_formality"]) == ("", "", 0)


def test_closets_are_separate(auth, app):
    upload(auth, [("a.jpg", jpeg())], "top")
    mine = item_rows(app)[0]
    sam = new_profile(auth, "Sam")
    assert "Sam" in auth.get("/").get_data(as_text=True)
    assert auth.get("/").get_data(as_text=True).count('class="tile"') == 0
    upload(auth, [("b.jpg", jpeg()), ("c.jpg", jpeg())], "shoes")
    assert auth.get("/").get_data(as_text=True).count('class="tile"') == 2
    # Sam can't open or delete my item
    assert auth.get(f"/items/{mine['id']}").status_code == 404
    t = auth.csrf("/")
    assert auth.post(f"/items/{mine['id']}/delete", data={"csrf_token": t}).status_code == 404
    assert auth.get(f"/items/status?ids={mine['id']}").get_json()["items"] == []
    use(auth, 1)
    page = auth.get("/").get_data(as_text=True)
    assert page.count('class="tile"') == 1
    rows = {r["id"]: r["profile_id"] for r in item_rows(app)}
    assert sorted(rows.values()) == [1, sam, sam]


def test_login_with_several_profiles_asks_who(client, app):
    t = client.csrf("/login")
    client.post("/login", data={"csrf_token": t, "password": PASSWORD})
    new_profile(client, "Sam")
    client.post("/logout", data={"csrf_token": client.csrf("/")})
    t = client.csrf("/login")
    r = client.post("/login", data={"csrf_token": t, "password": PASSWORD})
    assert r.headers["Location"].endswith("/profiles/")
    html = client.get("/profiles/").get_data(as_text=True)
    assert "Who's getting dressed?" in html and "Default" in html and "Sam" in html


def test_body_photos_and_outfits_are_separate(auth, app):
    seed(auth, app)
    suggest(auth)
    auth.post("/outfits/0/worn", data={"csrf_token": auth.csrf("/outfits/")})
    t = auth.csrf("/me")
    auth.post("/me/upload", data={"csrf_token": t, "photo": (io.BytesIO(jpeg((600, 1200))), "me.jpg")},
              content_type="multipart/form-data")
    sam = new_profile(auth, "Sam")
    # switching drops the other person's suggestions
    assert draft(auth) is None
    assert "Add a photo of yourself" in auth.get("/me").get_data(as_text=True)
    assert "No saved outfits yet" in auth.get("/outfits/saved").get_data(as_text=True)
    suggest(auth)
    assert draft(auth)["outfits"] == []  # Sam's closet is empty
    assert "tops" in " ".join(draft(auth)["notes"])
    conn = connect(app.config["DB_PATH"])
    assert conn.execute("SELECT COUNT(*) FROM wear_log WHERE profile_id = ?", (sam,)).fetchone()[0] == 0
    conn.close()
    # an old draft from profile 1 can't be acted on as Sam
    with auth.session_transaction() as s:
        s["draft"] = {"profile_id": 1, "ctx": {"occasion": "casual", "weather": "mild", "rain": False},
                      "seed": 1, "outfits": [], "notes": []}
    assert auth.post("/outfits/again", data={"csrf_token": auth.csrf("/outfits/")}).status_code == 400


def test_avoided_colors_never_suggested(auth, app):
    seed(auth, app)
    edit_notes(auth, 1, "Me", avoid=["white", "denim"])
    for _ in range(6):
        suggest(auth, "casual", "mild")
        outs = resolved(app, draft(auth))
        assert outs
        for o in outs:
            assert not any(R.color(p) in ("white", "denim") for p in R.pieces(o))


def test_avoid_everything_explains(auth, app):
    seed(auth, app, [r for r in CLOSET if r[0] != "shoes"] + [("shoes", "Sneakers", "white", "solid", 2, 2, "")])
    edit_notes(auth, 1, "Me", avoid=["white"])
    suggest(auth, "casual", "mild")
    assert "colors you avoid" in " ".join(draft(auth)["notes"])


def test_favorite_colors_lean_in_and_show_in_reason(auth, app):
    seed(auth, app)
    def share_with_green():
        n = 0
        for _ in range(8):
            suggest(auth, "casual", "warm")
            n += sum(1 for o in resolved(app, draft(auth))
                     if any(R.color(p) == "olive" for p in R.pieces(o)))
        return n
    before = share_with_green()
    edit_notes(auth, 1, "Me", favorite=["olive"])
    after = share_with_green()
    assert after > before
    html = auth.get("/outfits/").get_data(as_text=True)
    if "olive" in html.lower():
        assert "your favorite olive" in html.lower()


def test_preferred_formality_nudges_within_occasion(auth, app):
    seed(auth, app)

    def avg_formality():
        vals = []
        for _ in range(8):
            suggest(auth, "casual", "mild")
            for o in resolved(app, draft(auth)):
                vals += [R.formality(p) for p in R.pieces(o)]
        return mean(vals)
    plain = avg_formality()
    edit_notes(auth, 1, "Me", formality="3")
    smarter = avg_formality()
    assert smarter > plain
    # still within casual limits
    for o in resolved(app, draft(auth)):
        assert all(R.formality(p) <= 3 or o["outer"] is p for p in R.pieces(o))


def test_style_notes_validation(auth, app):
    page = edit_notes(auth, 1, "Me", favorite=["red"], avoid=["red"]).get_data(as_text=True)
    assert "can&#39;t be both" in page
    page = edit_notes(auth, 1, "", favorite=["red"]).get_data(as_text=True)
    assert "Give the profile a name" in page
    edit_notes(auth, 1, "Francisco", favorite=["navy", "nonsense"], avoid=["orange"], formality="9")
    conn = connect(app.config["DB_PATH"])
    p = conn.execute("SELECT * FROM profile WHERE id = 1").fetchone()
    conn.close()
    assert (p["name"], p["favorite_colors"], p["avoid_colors"], p["preferred_formality"]) == \
        ("Francisco", "navy", "orange", 0)


def test_delete_profile(auth, app):
    upload(auth, [("a.jpg", jpeg())], "top")
    sam = new_profile(auth, "Sam")
    upload(auth, [("b.jpg", jpeg())], "top")
    seed(auth, app, CLOSET[:9])
    suggest(auth)
    auth.post("/outfits/0/worn", data={"csrf_token": auth.csrf("/outfits/")})
    sams = [r for r in item_rows(app) if r["profile_id"] == sam]
    files = [app.config["MEDIA_DIR"] / "originals" / f"{r['image_id']}.jpg" for r in sams]
    assert all(f.exists() for f in files)

    t = auth.csrf(f"/profiles/{sam}/delete")
    auth.post(f"/profiles/{sam}/delete", data={"csrf_token": t})  # no confirm tick
    assert len(item_rows(app)) == 1 + len(sams)
    r = auth.post(f"/profiles/{sam}/delete", data={"csrf_token": t, "confirm": "yes"},
                  follow_redirects=True)
    assert "A backup from just before" in r.get_data(as_text=True)
    rows = item_rows(app)
    assert len(rows) == 1 and rows[0]["profile_id"] == 1
    assert not any(f.exists() for f in files)
    conn = connect(app.config["DB_PATH"])
    for table in ("outfit", "wear_log", "body_photo"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE profile_id = ?", (sam,)).fetchone()[0] == 0
    conn.close()
    assert "Default" in auth.get("/").get_data(as_text=True)  # switched back
    pre = [p for p in backup.list_backups(app.config["BACKUP_DIR"]) if "pre-delete" in p.name]
    assert len(pre) == 1
    # the safety backup restores Sam
    backup.restore_backup(pre[0], app.config["DB_PATH"], app.config["MEDIA_DIR"], app.config["BACKUP_DIR"])
    assert {r["profile_id"] for r in item_rows(app)} == {1, sam}
    # the last profile can't be deleted
    t = auth.csrf("/profiles/")
    auth.post(f"/profiles/{sam}/delete", data={"csrf_token": t, "confirm": "yes"})
    r = auth.get("/profiles/1/delete", follow_redirects=True).get_data(as_text=True)
    assert "only profile" in r
