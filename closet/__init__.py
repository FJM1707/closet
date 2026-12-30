import json
import os
from datetime import timedelta
from pathlib import Path

from flask import Flask, flash, redirect, render_template, request, url_for
from flask_wtf.csrf import CSRFProtect
from werkzeug.exceptions import RequestEntityTooLarge

from . import (auth, backup, body, db, feedback, images, items, laundry, outfits, planner,
               profiles, today)

csrf = CSRFProtect()

BASE_DIR = Path(__file__).resolve().parent.parent


def load_config(test_config=None):
    instance_dir = Path(os.environ.get("CLOSET_INSTANCE", BASE_DIR / "instance"))
    data_dir = Path(os.environ.get("CLOSET_DATA", BASE_DIR / "data"))
    model_dir = Path(os.environ.get("CLOSET_MODELS", BASE_DIR / "models"))

    secrets_file = instance_dir / "secrets.json"
    if not secrets_file.exists():
        raise SystemExit(
            f"{secrets_file} not found. Run: .venv/bin/python scripts/set_password.py"
        )
    secrets = json.loads(secrets_file.read_text())

    config = dict(
        INSTANCE_DIR=instance_dir,
        SECRET_KEY=secrets["SECRET_KEY"],
        PASSWORD_HASH=secrets["PASSWORD_HASH"],
        DATA_DIR=data_dir,
        DB_PATH=data_dir / "closet.db",
        MEDIA_DIR=data_dir / "media",
        BACKUP_DIR=data_dir / "backups",
        MODEL_DIR=model_dir,
        # A batch of iPad photos can be large; restore raises this per request.
        MAX_CONTENT_LENGTH=300 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=False,  # set True once TLS is in place
        PERMANENT_SESSION_LIFETIME=timedelta(days=365),  # log in once per device
    )
    if test_config:
        config.update(test_config)
    return config


def create_app(test_config=None):
    config = load_config(test_config)
    app = Flask(__name__, instance_path=str(config["INSTANCE_DIR"]))
    app.config.update(config)

    data_dir = app.config["DATA_DIR"]
    data_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(data_dir, 0o700)
    images.ensure_dirs(app.config["MEDIA_DIR"])
    app.config["BACKUP_DIR"].mkdir(exist_ok=True)

    csrf.init_app(app)
    db.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(items.bp)
    app.register_blueprint(backup.bp)
    app.register_blueprint(body.bp)
    app.register_blueprint(outfits.bp)
    app.register_blueprint(profiles.bp)
    app.register_blueprint(today.bp)
    app.register_blueprint(laundry.bp)
    app.register_blueprint(feedback.bp)
    app.register_blueprint(planner.bp)
    app.context_processor(profiles.nav_context)
    app.before_request(auth.require_login)
    app.jinja_env.globals["image_url"] = items.image_url

    @app.route("/more")
    def more():
        return render_template("more.html")

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_e):
        flash("That upload is too large. Try fewer photos at a time.")
        return redirect(request.referrer or url_for("items.closet"))

    @app.after_request
    def security_headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self'; style-src 'self'; "
            "script-src 'self'; form-action 'self'; frame-ancestors 'none'"
        )
        return resp

    return app
