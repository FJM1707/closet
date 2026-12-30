import io
import json
import sqlite3
import zipfile

from PIL import Image, ImageDraw

from closet import backup, db as dbmod
from conftest import item_rows, jpeg, upload
from test_worker import run

GOOD_POINTS = {  # tapped in a "wrong" left/right order on purpose
    "p0_x": "0.62", "p0_y": "0.22", "p1_x": "0.38", "p1_y": "0.23",
    "p2_x": "0.40", "p2_y": "0.50", "p3_x": "0.60", "p3_y": "0.50",
    "p4_x": "0.45", "p4_y": "0.92", "p5_x": "0.55", "p5_y": "0.92",
}


def body_row(app):
    conn = dbmod.connect(app.config["DB_PATH"])
    row = conn.execute("SELECT * FROM body_photo").fetchone()
    conn.close()
    return row


def upload_body(auth, data=None):
    t = auth.csrf("/me")
    return auth.post("/me/upload", data={
        "csrf_token": t, "photo": (io.BytesIO(data or jpeg((900, 1600), exif=False)), "me.HEIC")},
        content_type="multipart/form-data")


def set_points(auth, points=GOOD_POINTS):
    t = auth.csrf("/me/points")
    return auth.post("/me/points", data={"csrf_token": t, **points}, follow_redirects=True)


def person_mask(img):
    rgba = img.convert("RGBA")
    m = Image.new("L", img.size, 0)
    w, h = img.size
    ImageDraw.Draw(m).rectangle((w * 0.35, h * 0.1, w * 0.65, h * 0.95), fill=255)
    rgba.putalpha(m)
    return rgba


def test_board_needs_photo_then_points(auth):
    r = auth.get("/dress")
    assert r.status_code == 302 and r.headers["Location"].endswith("/me")
    upload_body(auth)
    r = auth.get("/dress")
    assert r.headers["Location"].endswith("/me/points")


def test_points_sorted_and_saved(auth, app):
    upload_body(auth)
    page = set_points(auth).get_data(as_text=True)
    assert "Body points saved" in page
    lm = json.loads(body_row(app)["landmarks"])
    assert lm["shoulder_l"] == [0.38, 0.23] and lm["shoulder_r"] == [0.62, 0.22]


def test_points_validation(auth, app):
    upload_body(auth)
    bad_order = {**GOOD_POINTS, "p4_y": "0.30", "p5_y": "0.30"}  # ankles above hips
    outside = {**GOOD_POINTS, "p0_x": "1.4"}
    missing = {k: v for k, v in GOOD_POINTS.items() if k != "p5_y"}
    same = {**GOOD_POINTS, "p1_x": "0.62"}
    for pts, msg in [(bad_order, "top to bottom"), (outside, "outside"),
                     (missing, "all six"), (same, "too close")]:
        page = set_points(auth, pts).get_data(as_text=True)
        assert msg in page, msg
        assert body_row(app)["landmarks"] is None


def test_board_page_data(auth, app):
    upload(auth, [("a.jpg", jpeg())], "top")
    upload(auth, [("b.jpg", jpeg())], "shoes")
    upload_body(auth)
    set_points(auth)
    html = auth.get("/dress").get_data(as_text=True)
    raw = html.split('id="board-data">')[1].split("</script>")[0]
    board = json.loads(raw)
    assert board["body"]["width"] == 900 and board["body"]["height"] == 1600
    assert set(board["body"]["landmarks"]) == {
        "shoulder_l", "shoulder_r", "hip_l", "hip_r", "ankle_l", "ankle_r"}
    assert sorted(i["category"] for i in board["items"]) == ["shoes", "top"]
    assert html.count('class="tray-item"') == 2
    assert "Tops <span>1</span>" in html and "Shoes <span>1</span>" in html
    assert "Dresses <span>0</span>" in html and "Nothing here yet" in html


def test_body_processed_first_and_not_cropped(auth, app):
    upload(auth, [("a.jpg", jpeg())], "top")
    upload_body(auth)
    run(app, person_mask)
    assert body_row(app)["bg_status"] == "done"
    assert item_rows(app)[0]["bg_status"] == "pending"  # item waits its turn
    b = body_row(app)
    cut = Image.open(app.config["MEDIA_DIR"] / "cutouts" / f"{b['image_id']}.webp")
    assert cut.size == (b["width"], b["height"])  # same frame as the original
    assert f"/media/cutouts/{b['image_id']}.webp" in auth.get("/me").get_data(as_text=True)


def test_replace_and_delete_body(auth, app):
    upload_body(auth)
    first = body_row(app)["image_id"]
    set_points(auth)
    upload_body(auth)
    b = body_row(app)
    media = app.config["MEDIA_DIR"]
    assert b["image_id"] != first and b["landmarks"] is None
    assert not (media / "originals" / f"{first}.jpg").exists()
    t = auth.csrf("/me/delete")
    auth.post("/me/delete", data={"csrf_token": t})
    assert body_row(app) is None
    assert not (media / "originals" / f"{b['image_id']}.jpg").exists()


def test_body_in_backup_and_restore(auth, app):
    upload_body(auth)
    set_points(auth)
    b = body_row(app)
    path = backup.create_backup(app.config["DB_PATH"], app.config["MEDIA_DIR"], app.config["BACKUP_DIR"])
    with zipfile.ZipFile(path) as z:
        assert f"media/originals/{b['image_id']}.jpg" in z.namelist()
        entries = {n: z.read(n) for n in z.namelist()}
    t = auth.csrf("/me/delete")
    auth.post("/me/delete", data={"csrf_token": t})
    backup.restore_backup(path, app.config["DB_PATH"], app.config["MEDIA_DIR"], app.config["BACKUP_DIR"])
    assert body_row(app)["landmarks"] == b["landmarks"]

    # A backup whose body photo file is missing is rejected.
    broken = {k: v for k, v in entries.items() if b["image_id"] not in k}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in broken.items():
            z.writestr(k, v)
    bad = app.config["BACKUP_DIR"] / "bad.zip"
    bad.write_bytes(buf.getvalue())
    try:
        backup.restore_backup(bad, app.config["DB_PATH"], app.config["MEDIA_DIR"], app.config["BACKUP_DIR"])
        raise AssertionError("should have been rejected")
    except backup.RestoreError as e:
        assert "missing" in str(e)


def test_migrates_v1_database(tmp_path):
    """A database made by the previous version keeps its items."""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.executescript("BEGIN;" + dbmod.MIGRATIONS[0] +
                       "\nINSERT INTO app_meta VALUES ('schema_version','1'); COMMIT;")
    conn.execute("INSERT INTO item (category, image_id, width, height) VALUES ('top', ?, 10, 10)",
                 ("a" * 32,))
    conn.commit()
    conn.close()
    dbmod.init_db(path)
    conn = sqlite3.connect(path)
    assert dbmod.schema_version(conn) == dbmod.SCHEMA_VERSION
    assert conn.execute("SELECT COUNT(*) FROM item").fetchone()[0] == 1
    conn.execute("SELECT * FROM body_photo").fetchall()
