from test_body import set_points, upload_body
from test_profiles import edit_notes, new_profile


def test_login_page_has_no_sidebar(client):
    html = client.get("/login").get_data(as_text=True)
    assert 'class="sidebar"' not in html and 'class="topbar"' in html


def test_sidebar_shows_tabs_and_character(auth, app):
    html = auth.get("/today/").get_data(as_text=True)
    assert 'class="sidebar"' in html and 'class="side-nav"' in html
    for tab in ("Today", "Items", "Outfits", "Calendar", "Dress up", "Laundry", "More"):
        assert f">{tab}</a>" in html
    assert 'class="navlink active" href="/today/"' in html
    # no photo yet: initial and a prompt to add one
    assert 'class="character-initial"' in html and "Add your photo" in html
    upload_body(auth)
    html = auth.get("/").get_data(as_text=True)
    assert 'class="character-stage"' in html and "/media/" in html and "character-initial" not in html
    assert 'class="navlink active" href="/"' in html


def test_sidebar_follows_profile_and_style_notes(auth, app):
    upload_body(auth)
    edit_notes(auth, 1, "Francisco", favorite=["navy", "olive"])
    html = auth.get("/today/").get_data(as_text=True)
    assert 'class="character-name">Francisco<' in html
    assert 'sw sw-navy' in html and 'sw sw-olive' in html and ">Profiles</a>" in html
    new_profile(auth, "Sam")
    html = auth.get("/today/").get_data(as_text=True)
    assert 'class="character-name">Sam<' in html and "character-initial" in html
    assert ">Switch person</a>" in html and "sw-navy" not in html


def test_home_screen_icon_without_login(client):
    html = client.get("/login").get_data(as_text=True)
    assert 'rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png"' in html
    assert 'name="apple-mobile-web-app-title" content="Closet"' in html
    r = client.get("/static/icons/apple-touch-icon.png")  # iOS fetches it before you log in
    assert r.status_code == 200 and r.mimetype == "image/png"
    from io import BytesIO
    from PIL import Image
    assert Image.open(BytesIO(r.data)).size == (180, 180)


def test_login_lasts_a_year(client):
    from datetime import datetime, timedelta, timezone
    from conftest import PASSWORD
    t = client.csrf("/login")
    r = client.post("/login", data={"csrf_token": t, "password": PASSWORD})
    cookie = r.headers["Set-Cookie"]
    expires = datetime.strptime(cookie.split("Expires=")[1].split(";")[0], "%a, %d %b %Y %H:%M:%S GMT")
    days = (expires.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)).days
    assert 363 <= days <= 365
