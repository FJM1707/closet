import time

from flask import (
    Blueprint, current_app, flash, redirect, render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash

from .db import get_db

bp = Blueprint("auth", __name__)

MAX_FAILURES = 5
WINDOW_SECONDS = 15 * 60

PUBLIC_ENDPOINTS = {"auth.login", "static"}


def require_login():
    if request.endpoint in PUBLIC_ENDPOINTS:
        return None
    if not session.get("authed"):
        return redirect(url_for("auth.login"))
    return None


def _recent_failures(ip):
    cutoff = time.time() - WINDOW_SECONDS
    db = get_db()
    db.execute("DELETE FROM login_failure WHERE failed_at < ?", (cutoff,))
    row = db.execute(
        "SELECT COUNT(*) AS n, MIN(failed_at) AS first FROM login_failure WHERE ip = ?",
        (ip,),
    ).fetchone()
    db.commit()
    return row["n"], row["first"]


@bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("authed"):
        return redirect(url_for("today.index"))

    ip = request.remote_addr or "unknown"
    count, first = _recent_failures(ip)
    if count >= MAX_FAILURES:
        wait = int((first + WINDOW_SECONDS - time.time()) // 60) + 1
        return render_template("login.html", locked=wait), 429

    if request.method == "POST":
        password = request.form.get("password", "")
        if check_password_hash(current_app.config["PASSWORD_HASH"], password):
            db = get_db()
            db.execute("DELETE FROM login_failure WHERE ip = ?", (ip,))
            db.commit()
            session.clear()
            session["authed"] = True
            session.permanent = True
            if db.execute("SELECT COUNT(*) FROM profile").fetchone()[0] > 1:
                return redirect(url_for("profiles.choose"))
            return redirect(url_for("today.index"))

        db = get_db()
        db.execute(
            "INSERT INTO login_failure (ip, failed_at) VALUES (?, ?)", (ip, time.time())
        )
        db.commit()
        current_app.logger.warning("Failed login from %s", ip)
        flash("Wrong password.")
        return redirect(url_for("auth.login"))

    return render_template("login.html", locked=None)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
