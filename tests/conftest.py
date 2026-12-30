import io
import json
import re
import secrets
from pathlib import Path

import pytest
from PIL import Image
from werkzeug.security import generate_password_hash

PASSWORD = "test-password-123"
BASE_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def app(tmp_path, monkeypatch):
    inst = tmp_path / "instance"
    inst.mkdir()
    (inst / "secrets.json").write_text(json.dumps({
        "SECRET_KEY": secrets.token_hex(16),
        "PASSWORD_HASH": generate_password_hash(PASSWORD, method="scrypt"),
    }))
    monkeypatch.setenv("CLOSET_INSTANCE", str(inst))
    monkeypatch.setenv("CLOSET_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("CLOSET_MODELS", str(BASE_DIR / "models"))
    from closet import create_app
    return create_app()


@pytest.fixture
def client(app):
    c = app.test_client()
    c.csrf = lambda path="/": csrf_from(c.get(path).get_data(as_text=True))
    return c


def csrf_from(html):
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m, "no csrf token on page"
    return m.group(1)


@pytest.fixture
def auth(client):
    token = client.csrf("/login")
    r = client.post("/login", data={"csrf_token": token, "password": PASSWORD})
    assert r.status_code == 302
    return client


def jpeg(size=(1200, 900), color=(180, 40, 40), exif=True):
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    if exif:
        ex = Image.Exif()
        ex[0x0112] = 6            # orientation: rotate 90
        ex[0x010F] = "TestPhone"  # camera make
        img.save(buf, "JPEG", exif=ex)
    else:
        img.save(buf, "JPEG")
    return buf.getvalue()


def heic(size=(1000, 800), color=(40, 80, 160)):
    from pillow_heif import register_heif_opener
    register_heif_opener()
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "HEIF")
    return buf.getvalue()


def upload(client, files, category="top"):
    token = client.csrf("/")
    data = {"csrf_token": token, "category": category,
            "photos": [(io.BytesIO(b), name) for name, b in files]}
    return client.post("/items/upload", data=data, content_type="multipart/form-data")


def item_rows(app):
    from closet.db import connect
    conn = connect(app.config["DB_PATH"])
    rows = conn.execute("SELECT * FROM item ORDER BY id").fetchall()
    conn.close()
    return rows
