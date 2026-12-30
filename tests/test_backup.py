import io
import json
import sqlite3
import zipfile

from closet import backup
from conftest import item_rows, jpeg, upload
from test_worker import centre_mask, run


def media_files(app):
    root = app.config["MEDIA_DIR"]
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def make_backup(auth):
    token = auth.csrf("/backup/")
    r = auth.post("/backup/create", data={"csrf_token": token})
    assert r.status_code == 302
    return backup.list_backups(auth.application.config["BACKUP_DIR"])[0]


def test_backup_contents_and_download(auth, app):
    upload(auth, [("a.jpg", jpeg()), ("b.jpg", jpeg())], "top")
    run(app, centre_mask)
    path = make_backup(auth)
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        manifest = json.loads(z.read("manifest.json"))
    assert {"manifest.json", "closet.db"} <= names
    assert manifest["items"] == 2 and manifest["files"] == len(media_files(app)) == 6
    assert {f"media/{f}" for f in media_files(app)} <= names

    r = auth.get(f"/backup/download/{path.name}")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    assert "attachment" in r.headers["Content-Disposition"]
    assert auth.get("/backup/download/..%2Fcloset.db").status_code == 404


def test_round_trip_restore_from_saved(auth, app):
    upload(auth, [("a.jpg", jpeg()), ("b.jpg", jpeg())], "top")
    run(app, centre_mask)
    before_items = [dict(r) for r in item_rows(app)]
    before_files = media_files(app)
    path = make_backup(auth)

    # Change things after the backup: delete one, edit one, add one.
    first, second = item_rows(app)
    t = auth.csrf(f"/items/{first['id']}/delete")
    auth.post(f"/items/{first['id']}/delete", data={"csrf_token": t})
    t = auth.csrf(f"/items/{second['id']}")
    auth.post(f"/items/{second['id']}", data={"csrf_token": t, "category": "shoes", "name": "changed"})
    upload(auth, [("c.jpg", jpeg())], "dress")
    assert media_files(app) != before_files

    # Restore without confirmation does nothing.
    t = auth.csrf(f"/backup/restore/{path.name}")
    auth.post(f"/backup/restore/{path.name}", data={"csrf_token": t})
    assert len(item_rows(app)) == 2 and item_rows(app)[-1]["category"] == "dress"

    r = auth.post(f"/backup/restore/{path.name}", data={"csrf_token": t, "confirm": "yes"})
    assert r.status_code == 302
    assert [dict(r) for r in item_rows(app)] == before_items
    assert media_files(app) == before_files
    page = auth.get("/").get_data(as_text=True)
    assert "Restored 2 items" in page

    # A safety backup of the pre-restore state exists and holds the edited data.
    safety = [p for p in backup.list_backups(app.config["BACKUP_DIR"]) if "pre-restore" in p.name]
    assert len(safety) == 1
    with zipfile.ZipFile(safety[0]) as z:
        assert json.loads(z.read("manifest.json"))["items"] == 2
    # Images still serve after restore.
    item = item_rows(app)[0]
    assert auth.get(f"/media/originals/{item['image_id']}.jpg").status_code == 200


def test_restore_from_uploaded_file(auth, app):
    upload(auth, [("a.jpg", jpeg())], "bottom")
    path = make_backup(auth)
    data = path.read_bytes()
    # wipe the server copy so only the uploaded file can restore
    for p in backup.list_backups(app.config["BACKUP_DIR"]):
        p.unlink()
    t = auth.csrf(f"/items/{item_rows(app)[0]['id']}/delete")
    auth.post(f"/items/{item_rows(app)[0]['id']}/delete", data={"csrf_token": t})
    assert item_rows(app) == []

    t = auth.csrf("/backup/")
    r = auth.post("/backup/restore-upload", data={
        "csrf_token": t, "confirm": "yes", "backup": (io.BytesIO(data), "closet.zip")},
        content_type="multipart/form-data")
    assert r.status_code == 302
    rows = item_rows(app)
    assert len(rows) == 1 and rows[0]["category"] == "bottom"
    assert (app.config["MEDIA_DIR"] / "originals" / f"{rows[0]['image_id']}.jpg").exists()
    leftovers = [p.name for p in app.config["DATA_DIR"].iterdir() if p.name.startswith(".")]
    assert all(n == ".migrate.lock" for n in leftovers), leftovers


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_restore_rejects_bad_files(auth, app):
    upload(auth, [("a.jpg", jpeg())], "top")
    good = make_backup(auth)
    with zipfile.ZipFile(good) as z:
        good_entries = {n: z.read(n) for n in z.namelist()}
    before = [dict(r) for r in item_rows(app)]
    before_files = media_files(app)

    manifest = good_entries["manifest.json"]
    newer = json.loads(manifest)
    newer["schema_version"] = 999
    cases = {
        "not a zip": b"hello",
        "path traversal": _zip({**good_entries, "../evil.txt": b"x"}),
        "absolute path": _zip({**good_entries, "/etc/evil": b"x"}),
        "unexpected file": _zip({**good_entries, "media/originals/run.sh": b"x"}),
        "no manifest": _zip({k: v for k, v in good_entries.items() if k != "manifest.json"}),
        "corrupt db": _zip({**good_entries, "closet.db": b"SQLite format 3\x00" + b"\x00" * 200}),
        "newer schema": _zip({**good_entries, "manifest.json": json.dumps(newer)}),
        "missing photo": _zip({k: v for k, v in good_entries.items()
                               if not k.startswith("media/originals/")}),
    }
    for label, data in cases.items():
        t = auth.csrf("/backup/")
        r = auth.post("/backup/restore-upload", data={
            "csrf_token": t, "confirm": "yes", "backup": (io.BytesIO(data), "x.zip")},
            content_type="multipart/form-data", follow_redirects=True)
        page = r.get_data(as_text=True)
        assert "Restore cancelled, nothing changed" in page, label
        assert [dict(r) for r in item_rows(app)] == before, label
        assert media_files(app) == before_files, label
    assert not (app.config["DATA_DIR"].parent / "evil.txt").exists()
    # Rejected restores never create a safety backup.
    assert not any("pre-restore" in p.name for p in backup.list_backups(app.config["BACKUP_DIR"]))


def test_restore_with_open_connection(auth, app):
    """Restoring while another process holds the DB open (like the worker)."""
    upload(auth, [("a.jpg", jpeg())], "top")
    path = make_backup(auth)
    upload(auth, [("b.jpg", jpeg())], "top")
    other = sqlite3.connect(app.config["DB_PATH"])
    other.execute("SELECT COUNT(*) FROM item").fetchone()
    backup.restore_backup(path, app.config["DB_PATH"], app.config["MEDIA_DIR"],
                          app.config["BACKUP_DIR"])
    assert other.execute("SELECT COUNT(*) FROM item").fetchone()[0] == 1
    other.close()
    ok = sqlite3.connect(app.config["DB_PATH"]).execute("PRAGMA integrity_check").fetchone()[0]
    assert ok == "ok"


def test_prune_keeps_ten(auth, app):
    for _ in range(12):
        backup.create_backup(app.config["DB_PATH"], app.config["MEDIA_DIR"], app.config["BACKUP_DIR"])
    assert len(backup.list_backups(app.config["BACKUP_DIR"])) == 10
