# Closet

Self-hosted wardrobe app. Flask + SQLite + photos on disk. Used from Safari on an
iPad over home Wi-Fi. Runs on a Debian 13 laptop now, moves to a Raspberry Pi later.

## Hard rules

- No cloud services, no outside APIs, no CDNs. All JS/CSS/fonts are served from
  `closet/static/`. The app must work with the internet unplugged.
- No public access. The server binds only to the LAN interface's IPv4 address
  (see `run.sh`), never `0.0.0.0`, and never on `tailscale0` or Docker bridges.
  The firewall allows port 8000 only from the home LAN subnet. No port forwarding.
- Every route except `/login` and `/static/*` requires the login session.
- Never commit secrets or user data. `instance/` (secret key, password hash),
  `data/` (SQLite DB, photos, backups) and `models/` (170 MB model) are
  gitignored. Do not weaken `.gitignore`.
- Background removal runs locally (rembg + onnxruntime, model
  `isnet-general-use` in `models/`). The model is downloaded once by
  `scripts/download_model.py`; the worker must never download at runtime.
  If removal fails or looks wrong, keep the original photo (bg_status=failed).
- Color and type detection also run locally in the worker: color from the
  cutout's pixels, type from CLIP (quantized ONNX in `models/clip/`, text
  embeddings cached in `text_cache.json`). Detected values are only
  suggestions; the user confirms them on the edit page (`details_confirmed`).
- All outfit rules live in `closet/rules.py` (hard rules in `violations()` /
  `slot_problem()`, preferences in `score()`, reasons in `explain()`).
  `closet/outfits.py` only searches combinations and handles the screen.
  Don't scatter rule logic elsewhere.
- Profiles (`closet/profiles.py`): every query is scoped with `pid()`; each
  person has their own items, body photo, outfits, wear log, ratings,
  never-pair list, plans and style notes (favorite/avoid colors, preferred
  formality). Profiles share the one household password; they separate
  closets, they are not a security boundary. Profile 1 is the original closet.
- Daily use: `today.py` (one outfit for the tapped weather, household-wide in
  `day_weather`), `laundry.py` (clean/dirty; dirty pieces are never suggested;
  after "wear" the user picks what goes to the wash), `feedback.py` (thumbs
  up/down per item set, never-pair list), `planner.py` (calendar of planned and
  worn outfits). Ratings and never-pairs reach the rules through `full_ctx()`
  in outfits.py; how they change scores is in rules.py (`learn()`).
- Piece placement on the body (`FIT` in `closet/render.py`) is shared by the
  outfit previews and `board.js`; change it in one place only.
- The body photo is personal: only served to a logged-in session, never cropped
  (its cutout keeps the original frame so body points stay aligned).
- Do not change the firewall, system packages or services without telling the
  user exactly what will change and getting a yes first.

## Security baseline

- Password: one household password, scrypt hash in `instance/secrets.json`
  (mode 600), set with `scripts/set_password.py`. Never store or log plaintext.
- Sessions: signed cookie, HttpOnly, SameSite=Lax; session cleared on login;
  lasts a year so each device logs in once (the user chose this).
  Set `SESSION_COOKIE_SECURE` once TLS is added.
- Failed logins are rate limited per IP (stored in SQLite).
- CSRF token on every POST form (Flask-WTF).
- Uploads: re-encode with Pillow to JPEG, apply EXIF orientation, strip all
  metadata (removes GPS), cap size. Filenames are server-generated UUIDs; never
  use the client filename. HEIC is supported via pillow-heif.
- Use parameterized SQL only.
- Backups contain only `closet.db` + `media/` (never `instance/`). Restore
  validates every zip entry name against a strict pattern, rebuilds paths
  itself, checks DB integrity and that every item's photo is present, takes a
  `-pre-restore` safety backup, then swaps the DB via SQLite's backup API.

## Layout

```
closet/            Flask package (create_app in __init__.py)
  auth.py          login/logout, rate limit, login guard
  items.py         closet grid, multi-upload, filters, item details, delete, media
  attributes.py    vocabulary: colors, patterns, types, formality, warmth, layers
  analyze.py       local color + clothing-type detection (CLIP)
  images.py        HEIC/JPEG ingest, thumbnails, cutout creation
  body.py          body photo, body points, dress-up board page
  rules.py         ALL outfit rules
  outfits.py       outfit suggestions, swap/lock, save, wear log
  render.py        outfit preview images + shared FIT placement table
  worker.py        background process: bg removal, then color/type detection
  backup.py        manual backup/restore
  db.py            sqlite connection + numbered migrations
  templates/ static/
scripts/           set_password.py, download_model.py
tests/             pytest suite (real-model tests skip if models/ is empty)
tests/browser/     headless Firefox test of the board (./tests/browser/run.sh)
run.sh             starts the worker + gunicorn bound to the LAN IP
instance/          secrets (gitignored)
models/            rembg model (gitignored)
data/              closet.db, media/{originals,thumbs,cutouts}, backups/, cache/, tmp/ (gitignored)
```

Categories (fixed): top, bottom, dress, mid, outer, shoes, accessory.
Item images are named by `image_id` (uuid hex); the cutout is used when
`bg_status = 'done'` and `use_cutout = 1`, otherwise the original.

Paths can be overridden with `CLOSET_INSTANCE` and `CLOSET_DATA`; the interface
with `CLOSET_IFACE` (default `wlo1`; on the Pi likely `wlan0` or `eth0`).

## Running

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python scripts/download_model.py   # once, needs internet
.venv/bin/python scripts/set_password.py     # in a real terminal
./run.sh                                     # http://<hostname>.local:8000
.venv/bin/python -m pytest -q                # run before every commit
./tests/browser/run.sh                       # after changing board/points JS
```

The worker peaks around 1.3 GB RAM while removing a background (~4-5 s per
photo on the laptop) and unloads the model after 5 idle minutes. On a Pi use
4 GB+ RAM and expect it to be several times slower; `CLOSET_BG_THREADS` sets
the onnxruntime thread count (default 2).

## Stack conventions

- Python 3.13, plain Flask blueprints, `sqlite3` from the stdlib (no ORM).
- Schema changes: append a migration to `MIGRATIONS` in `db.py`; never edit a shipped one.
- Mobile-first templates sized for iPad Safari; plain CSS, minimal vanilla JS.
- Look and feel: every color, font, gradient, shadow and radius is a variable in
  `closet/static/theme.css` (light + dark). `style.css` must not contain color
  literals; add a token to theme.css instead. Fonts (Nunito, DM Sans, OFL) are
  local woff2 files in `closet/static/fonts/`. Icons/sparkles are SVG masks in
  `closet/static/img/` so they take their color from the theme. Style: grown-up
  early-2000s fashion-doll glam (deep plum, hot pink, lilac, icy blue, glossy
  pills, small sparkles), never childish.
- The styling screen (`/dress`) is the person on the left third and an open
  closet on the right (rods for tops/layers/dresses/bottoms, cubbies for
  accessories, shoe shelf); portrait stacks them. Save and "Style me" call
  `/dress/save` and `/dress/style-me` (JSON + X-CSRFToken).
  Touch targets are at least 48px, normally 56px (`--tap`).
- Every new feature gets tests in `tests/`; restore/backup changes must keep
  the malicious-zip cases in `tests/test_backup.py` passing.

## Phases (current: 7, after 3-6)

0. Setup: git, venv, login, LAN-only access. (done)
1. MVP (done): closet screen, item details with local detection, manual
   backup/restore, outfit suggestions (occasion + weather), swap/lock/save/worn.
2. Dress-up board: body photo + points and the board are done. Remaining:
   saving board positions per outfit, remembered fit per item, swiping
   through items of one category.
3. Profiles with style notes (done).
4. Laundry status (done). 5. Outfit ratings and never-pair list (done).
6. Calendar of planned/worn outfits and the Today screen (done). 7. Move to Raspberry Pi
   (gunicorn + systemd, data folder copied with rsync).
