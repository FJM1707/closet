import pytest
from PIL import Image, ImageDraw

from closet import worker
from conftest import BASE_DIR, item_rows, jpeg, upload


def centre_mask(img):
    """Fake model: keep a centred rectangle."""
    rgba = img.convert("RGBA")
    mask = Image.new("L", img.size, 0)
    w, h = img.size
    ImageDraw.Draw(mask).rectangle((w // 4, h // 4, 3 * w // 4, 3 * h // 4), fill=255)
    rgba.putalpha(mask)
    return rgba


def run(app, fn):
    return worker.process_one(app.config["DB_PATH"], app.config["MEDIA_DIR"], fn)


def test_cutout_success(auth, app):
    upload(auth, [("a.jpg", jpeg())])
    assert run(app, centre_mask) is True
    item = item_rows(app)[0]
    assert item["bg_status"] == "done"
    media = app.config["MEDIA_DIR"]
    cut = Image.open(media / "cutouts" / f"{item['image_id']}.webp")
    assert cut.mode == "RGBA"
    assert cut.width < item["width"]  # cropped to the item
    page = auth.get("/").get_data(as_text=True)
    assert f"/media/cutouts/{item['image_id']}_t.webp" in page
    assert run(app, centre_mask) is False  # queue empty


def test_model_error_keeps_original(auth, app):
    upload(auth, [("a.jpg", jpeg())])

    def boom(img):
        raise RuntimeError("model crashed")

    run(app, boom)
    item = item_rows(app)[0]
    assert item["bg_status"] == "failed" and "RuntimeError" in item["bg_error"]
    media = app.config["MEDIA_DIR"]
    assert (media / "originals" / f"{item['image_id']}.jpg").exists()
    assert not (media / "cutouts" / f"{item['image_id']}.webp").exists()
    page = auth.get("/").get_data(as_text=True)
    assert f"/media/thumbs/{item['image_id']}.jpg" in page


@pytest.mark.parametrize("alpha", [0, 255])
def test_unusable_mask_keeps_original(auth, app, alpha):
    upload(auth, [("a.jpg", jpeg())])

    def flat(img):
        rgba = img.convert("RGBA")
        rgba.putalpha(alpha)
        return rgba

    run(app, flat)
    assert item_rows(app)[0]["bg_status"] == "failed"


def test_missing_model_keeps_original(auth, app, tmp_path):
    upload(auth, [("a.jpg", jpeg())])
    run(app, worker.Remover(tmp_path / "no-models"))
    item = item_rows(app)[0]
    assert item["bg_status"] == "failed" and "not installed" in item["bg_error"]


def test_retry_requeues(auth, app):
    upload(auth, [("a.jpg", jpeg())])
    run(app, centre_mask)
    item = item_rows(app)[0]
    token = auth.csrf(f"/items/{item['id']}")
    auth.post(f"/items/{item['id']}/retry", data={"csrf_token": token})
    assert item_rows(app)[0]["bg_status"] == "pending"


def test_deleted_while_processing(auth, app):
    upload(auth, [("a.jpg", jpeg())])
    item = item_rows(app)[0]

    def delete_midway(img):
        token = auth.csrf(f"/items/{item['id']}/delete")
        auth.post(f"/items/{item['id']}/delete", data={"csrf_token": token})
        return centre_mask(img)

    run(app, delete_midway)
    assert item_rows(app) == []
    assert list((app.config["MEDIA_DIR"] / "cutouts").iterdir()) == []


@pytest.mark.skipif(not worker.model_file(BASE_DIR / "models").exists(),
                    reason="model not downloaded")
def test_real_model_on_synthetic_shirt(auth, app, tmp_path):
    # A dark T-shirt shape on a light, slightly textured background.
    img = Image.new("RGB", (1200, 1200), (235, 232, 225))
    d = ImageDraw.Draw(img)
    for y in range(0, 1200, 40):
        d.line((0, y, 1200, y), fill=(225, 222, 214), width=2)
    d.polygon([(400, 250), (520, 220), (680, 220), (800, 250), (1000, 420), (900, 520),
               (820, 460), (820, 1000), (380, 1000), (380, 460), (300, 520), (200, 420)],
              fill=(30, 50, 90))
    path = tmp_path / "shirt.jpg"
    img.save(path, "JPEG", quality=92)
    upload(auth, [("shirt.jpg", path.read_bytes())])

    run(app, worker.Remover(BASE_DIR / "models"))
    item = item_rows(app)[0]
    assert item["bg_status"] == "done", item["bg_error"]
    cut = Image.open(app.config["MEDIA_DIR"] / "cutouts" / f"{item['image_id']}.webp")
    corner = cut.getpixel((2, 2))
    centre = cut.getpixel((cut.width // 2, cut.height // 2))
    assert corner[3] < 40 and centre[3] > 200
