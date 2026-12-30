import io

from PIL import Image

from conftest import heic, item_rows, jpeg, upload


def test_login_required(client):
    for path in ["/", "/items/1", "/backup/", "/media/thumbs/" + "a" * 32 + ".jpg"]:
        r = client.get(path)
        assert r.status_code == 302 and "/login" in r.headers["Location"], path


def test_upload_requires_csrf(auth):
    r = auth.post("/items/upload", data={"category": "top",
                  "photos": [(io.BytesIO(jpeg()), "a.jpg")]},
                  content_type="multipart/form-data")
    assert r.status_code == 400
    assert item_rows(auth.application) == []


def test_multi_upload_heic_and_bad_file(auth, app):
    r = upload(auth, [("a.jpg", jpeg()), ("b.HEIC", heic()), ("c.png", b"not an image")],
               category="outer")
    assert r.status_code == 302
    page = auth.get("/?c=outer").get_data(as_text=True)
    assert "Added 2 items" in page and "Couldn&#39;t read: c.png" in page

    rows = item_rows(app)
    assert [r["category"] for r in rows] == ["outer", "outer"]
    assert all(r["bg_status"] == "pending" for r in rows)
    media = app.config["MEDIA_DIR"]
    for r in rows:
        orig = Image.open(media / "originals" / f"{r['image_id']}.jpg")
        thumb = Image.open(media / "thumbs" / f"{r['image_id']}.jpg")
        assert orig.format == "JPEG" and thumb.format == "JPEG"
        assert max(thumb.size) <= 480
        assert len(orig.getexif()) == 0, "metadata must be stripped"
    # EXIF orientation 6 rotates the 1200x900 JPEG to portrait.
    assert (rows[0]["width"], rows[0]["height"]) == (900, 1200)
    # HEIC decoded at full size.
    assert (rows[1]["width"], rows[1]["height"]) == (1000, 800)


def test_filters(auth, app):
    upload(auth, [("a.jpg", jpeg())], "top")
    upload(auth, [("b.jpg", jpeg()), ("c.jpg", jpeg())], "shoes")
    tops = auth.get("/?c=top").get_data(as_text=True)
    shoes = auth.get("/?c=shoes").get_data(as_text=True)
    everything = auth.get("/").get_data(as_text=True)
    assert tops.count('class="tile"') == 1
    assert shoes.count('class="tile"') == 2
    assert everything.count('class="tile"') == 3
    for label in ["Tops", "Bottoms", "Dresses", "Mid layers", "Outer layers", "Shoes", "Accessories"]:
        assert label in everything
    # unknown filter falls back to all
    assert auth.get("/?c=hats").get_data(as_text=True).count('class="tile"') == 3


def test_edit_and_delete(auth, app):
    upload(auth, [("a.jpg", jpeg())], "top")
    item = item_rows(app)[0]
    token = auth.csrf(f"/items/{item['id']}")
    r = auth.post(f"/items/{item['id']}", data={
        "csrf_token": token, "category": "mid", "name": "Grey sweater", "type_mid": "Sweater",
        "color": "grey", "notes": "wool", "use_cutout": "1", "layer": "mid"})
    assert r.status_code == 302
    item = item_rows(app)[0]
    assert (item["category"], item["name"], item["color"], item["notes"]) == \
        ("mid", "Grey sweater", "grey", "wool")

    # invalid category rejected
    token = auth.csrf(f"/items/{item['id']}")
    auth.post(f"/items/{item['id']}", data={"csrf_token": token, "category": "hat"})
    assert item_rows(app)[0]["category"] == "mid"

    media = app.config["MEDIA_DIR"]
    orig = media / "originals" / f"{item['image_id']}.jpg"
    assert orig.exists()
    assert "delete grey sweater?" in auth.get(f"/items/{item['id']}/delete").get_data(as_text=True).lower()
    token = auth.csrf(f"/items/{item['id']}/delete")
    r = auth.post(f"/items/{item['id']}/delete", data={"csrf_token": token})
    assert r.status_code == 302
    assert item_rows(app) == []
    assert not orig.exists()
    assert auth.get(f"/items/{item['id']}").status_code == 404


def test_media_rejects_bad_names(auth):
    assert auth.get("/media/originals/..%2F..%2Fcloset.db").status_code == 404
    assert auth.get("/media/secrets/" + "a" * 32 + ".jpg").status_code == 404


def test_status_endpoint(auth, app):
    upload(auth, [("a.jpg", jpeg())])
    item = item_rows(app)[0]
    data = auth.get(f"/items/status?ids={item['id']},abc").get_json()
    assert data["items"][0]["status"] == "pending"
