"""Manual backup (zip of the database + media) and restore."""
import json
import re
import shutil
import sqlite3
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from flask import (
    Blueprint, abort, current_app, flash, redirect, render_template, request,
    send_from_directory, url_for,
)

from . import db as dbmod
from .images import MEDIA_NAME_RE, MEDIA_SUBDIRS

bp = Blueprint("backup", __name__, url_prefix="/backup")

FORMAT = 1
KEEP = 10
BACKUP_NAME_RE = re.compile(r"^closet-backup-\d{8}-\d{6}(-\d+)?(-pre-(restore|delete))?\.zip$")
MEMBER_RE = re.compile(
    r"^(manifest\.json|closet\.db|media/(" + "|".join(MEDIA_SUBDIRS) + r")/[0-9a-f]{32}(_t)?\.(jpg|webp))$"
)
MAX_MEMBERS = 100_000
MAX_RESTORE_UPLOAD = 8 * 1024**3


class BackupError(Exception):
    pass


class RestoreError(BackupError):
    pass


# ---------------------------------------------------------------- core logic

def _cfg():
    c = current_app.config
    return c["DB_PATH"], c["MEDIA_DIR"], c["BACKUP_DIR"]


def list_backups(backup_dir: Path):
    files = [p for p in backup_dir.iterdir() if p.is_file() and BACKUP_NAME_RE.match(p.name)]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def _prune(backup_dir: Path):
    for old in list_backups(backup_dir)[KEEP:]:
        old.unlink(missing_ok=True)


def create_backup(db_path: Path, media_dir: Path, backup_dir: Path, suffix="") -> Path:
    backup_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = backup_dir / f"closet-backup-{stamp}{suffix}.zip"
    n = 2
    while path.exists():
        path = backup_dir / f"closet-backup-{stamp}-{n}{suffix}.zip"
        n += 1

    media_bytes = sum(f.stat().st_size for f in media_dir.rglob("*") if f.is_file())
    if shutil.disk_usage(backup_dir).free < (media_bytes + db_path.stat().st_size) * 1.2:
        raise BackupError("Not enough free disk space for a backup.")

    tmp_db = backup_dir / f".snapshot-{uuid.uuid4().hex}.db"
    partial = path.with_suffix(".partial")
    try:
        # SQLite's backup API gives a consistent copy even while the app writes.
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(tmp_db)
        with dst:
            src.backup(dst)
        version = dbmod.schema_version(dst)
        items = dst.execute("SELECT COUNT(*) FROM item").fetchone()[0]
        src.close()
        dst.close()

        files = 0
        with zipfile.ZipFile(partial, "w") as z:
            z.write(tmp_db, "closet.db", compress_type=zipfile.ZIP_DEFLATED)
            for sub in MEDIA_SUBDIRS:
                for f in sorted((media_dir / sub).iterdir()):
                    if f.is_file() and MEDIA_NAME_RE.match(f.name):
                        # JPEG/WebP are already compressed.
                        z.write(f, f"media/{sub}/{f.name}", compress_type=zipfile.ZIP_STORED)
                        files += 1
            manifest = {
                "app": "closet",
                "format": FORMAT,
                "schema_version": version,
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "items": items,
                "files": files,
            }
            z.writestr("manifest.json", json.dumps(manifest, indent=2),
                       compress_type=zipfile.ZIP_DEFLATED)
        partial.rename(path)
    finally:
        tmp_db.unlink(missing_ok=True)
        partial.unlink(missing_ok=True)
    _prune(backup_dir)
    return path


def read_manifest(path: Path):
    try:
        with zipfile.ZipFile(path) as z:
            return json.loads(z.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        return None


def _validate_and_stage(zip_path: Path, staging: Path):
    """Check the zip strictly and extract it into staging. Returns the manifest."""
    try:
        z = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        raise RestoreError("That file isn't a Closet backup (not a zip).")
    with z:
        infos = z.infolist()
        if len(infos) > MAX_MEMBERS:
            raise RestoreError("Backup has too many files.")
        names = set()
        total = 0
        for info in infos:
            if info.is_dir():
                continue
            if not MEMBER_RE.match(info.filename):
                raise RestoreError(f"Unexpected file in backup: {info.filename[:80]}")
            if info.filename in names:
                raise RestoreError("Backup contains duplicate entries.")
            names.add(info.filename)
            total += info.file_size
        if "manifest.json" not in names or "closet.db" not in names:
            raise RestoreError("Backup is missing its manifest or database.")
        if total > shutil.disk_usage(staging.parent).free * 0.9:
            raise RestoreError("Not enough free disk space to restore this backup.")

        try:
            manifest = json.loads(z.read("manifest.json"))
        except ValueError:
            raise RestoreError("Backup manifest is unreadable.")
        if manifest.get("app") != "closet" or manifest.get("format") != FORMAT:
            raise RestoreError("That file isn't a Closet backup.")
        if not isinstance(manifest.get("schema_version"), int) or \
                manifest["schema_version"] > dbmod.SCHEMA_VERSION:
            raise RestoreError("Backup is from a newer version of Closet.")

        staging.mkdir()
        for sub in MEDIA_SUBDIRS:
            (staging / "media" / sub).mkdir(parents=True)
        # Paths are rebuilt from the validated names, never taken from the zip.
        for name in names:
            parts = name.split("/")
            target = staging.joinpath(*parts)
            written = 0
            with z.open(name) as src, open(target, "wb") as dst:
                while chunk := src.read(1024 * 1024):
                    written += len(chunk)
                    if written > z.getinfo(name).file_size:
                        raise RestoreError("Backup entry is larger than declared.")
                    dst.write(chunk)

    staged_db = staging / "closet.db"
    try:
        conn = sqlite3.connect(staged_db)
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise RestoreError("Backup database is damaged.")
        dbmod.migrate(conn)
        conn.execute("UPDATE item SET bg_status = 'pending' WHERE bg_status = 'processing'")
        conn.execute(
            "UPDATE body_photo SET bg_status = 'pending' WHERE bg_status = 'processing'"
        )
        conn.commit()
        rows = conn.execute(
            "SELECT image_id FROM item UNION ALL SELECT image_id FROM body_photo"
        ).fetchall()
        conn.close()
    except sqlite3.DatabaseError as e:
        raise RestoreError(f"Backup database is unreadable ({e}).")

    missing = sum(
        1 for (image_id,) in rows
        if not (staging / "media" / "originals" / f"{image_id}.jpg").exists()
    )
    if missing:
        raise RestoreError(f"Backup is incomplete: {missing} photo(s) missing.")
    return manifest


def restore_backup(zip_path: Path, db_path: Path, media_dir: Path, backup_dir: Path):
    """Replace the live database and media with a backup.

    Takes a safety backup of the current state first. Returns
    (manifest, safety_backup_path).
    """
    data_dir = db_path.parent
    staging = data_dir / f".restore-{uuid.uuid4().hex}"
    try:
        manifest = _validate_and_stage(zip_path, staging)
        safety = create_backup(db_path, media_dir, backup_dir, suffix="-pre-restore")

        # Copy the staged DB into the live one through SQLite's backup API, so
        # the WAL and any open connections stay consistent.
        src = sqlite3.connect(staging / "closet.db")
        live = sqlite3.connect(db_path, timeout=30)
        with live:
            src.backup(live)
        src.close()
        live.close()

        old_media = data_dir / f".media-old-{uuid.uuid4().hex}"
        media_dir.rename(old_media)
        (staging / "media").rename(media_dir)
        shutil.rmtree(old_media, ignore_errors=True)
        return manifest, safety
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# -------------------------------------------------------------------- routes

def _human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


@bp.route("/")
def index():
    _, _, backup_dir = _cfg()
    backups = []
    for p in list_backups(backup_dir):
        m = read_manifest(p) or {}
        backups.append({
            "name": p.name,
            "when": datetime.fromtimestamp(p.stat().st_mtime).strftime("%b %-d, %Y %-I:%M %p"),
            "size": _human(p.stat().st_size),
            "items": m.get("items", "?"),
            "pre_restore": p.name.endswith("-pre-restore.zip"),
            "pre_delete": p.name.endswith("-pre-delete.zip"),
        })
    return render_template("backup.html", backups=backups, keep=KEEP)


@bp.route("/create", methods=["POST"])
def create():
    try:
        path = create_backup(*_cfg())
    except BackupError as e:
        flash(str(e))
        return redirect(url_for("backup.index"))
    flash(f"Backup created: {path.name}. Tap Download to save it to the iPad.")
    return redirect(url_for("backup.index"))


@bp.route("/download/<name>")
def download(name):
    if not BACKUP_NAME_RE.match(name):
        abort(404)
    _, _, backup_dir = _cfg()
    return send_from_directory(backup_dir, name, as_attachment=True)


def _do_restore(zip_path):
    try:
        manifest, safety = restore_backup(zip_path, *_cfg())
    except BackupError as e:
        flash(f"Restore cancelled, nothing changed: {e}")
        return redirect(url_for("backup.index"))
    flash(
        f"Restored {manifest.get('items', '?')} items from the backup made "
        f"{manifest.get('created_at', '?')}. Your previous state was saved as {safety.name}."
    )
    return redirect(url_for("items.closet"))


@bp.route("/restore/<name>", methods=["GET", "POST"])
def restore_saved(name):
    if not BACKUP_NAME_RE.match(name):
        abort(404)
    _, _, backup_dir = _cfg()
    path = backup_dir / name
    if not path.exists():
        abort(404)
    if request.method == "POST":
        if request.form.get("confirm") != "yes":
            flash("Tick the box to confirm the restore.")
            return redirect(url_for("backup.restore_saved", name=name))
        return _do_restore(path)
    return render_template("backup_restore.html", name=name, manifest=read_manifest(path) or {})


@bp.route("/restore-upload", methods=["POST"])
def restore_upload():
    request.max_content_length = MAX_RESTORE_UPLOAD
    if request.form.get("confirm") != "yes":
        flash("Tick the box to confirm the restore.")
        return redirect(url_for("backup.index"))
    f = request.files.get("backup")
    if not f or not f.filename:
        flash("Choose a backup file.")
        return redirect(url_for("backup.index"))
    _, _, backup_dir = _cfg()
    tmp = backup_dir / f".upload-{uuid.uuid4().hex}.zip"
    try:
        f.save(tmp)
        return _do_restore(tmp)
    finally:
        tmp.unlink(missing_ok=True)
