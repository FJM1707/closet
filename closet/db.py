import fcntl
import sqlite3
from pathlib import Path

from flask import current_app, g

# Each entry upgrades the schema by one version. Never edit a shipped entry;
# append a new one instead.
MIGRATIONS = [
    # 1: profiles, items, login rate limiting
    """
    CREATE TABLE profile (
        id         INTEGER PRIMARY KEY,
        name       TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    INSERT INTO profile (id, name) VALUES (1, 'Default');

    CREATE TABLE item (
        id         INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL DEFAULT 1 REFERENCES profile (id),
        category   TEXT NOT NULL CHECK (category IN
                   ('top','bottom','dress','mid','outer','shoes','accessory')),
        name       TEXT NOT NULL DEFAULT '',
        color      TEXT NOT NULL DEFAULT '',
        notes      TEXT NOT NULL DEFAULT '',
        image_id   TEXT NOT NULL UNIQUE,
        width      INTEGER NOT NULL,
        height     INTEGER NOT NULL,
        bg_status  TEXT NOT NULL DEFAULT 'pending' CHECK (bg_status IN
                   ('pending','processing','done','failed')),
        bg_error   TEXT,
        use_cutout INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX item_profile_category ON item (profile_id, category);
    CREATE INDEX item_bg_status ON item (bg_status);

    CREATE TABLE login_failure (
        id        INTEGER PRIMARY KEY,
        ip        TEXT NOT NULL,
        failed_at REAL NOT NULL
    );
    CREATE INDEX login_failure_ip ON login_failure (ip, failed_at);
    """,
    # 2: one full-length body photo per profile, for the dress-up board
    """
    CREATE TABLE body_photo (
        id         INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL UNIQUE DEFAULT 1 REFERENCES profile (id),
        image_id   TEXT NOT NULL UNIQUE,
        width      INTEGER NOT NULL,
        height     INTEGER NOT NULL,
        bg_status  TEXT NOT NULL DEFAULT 'pending' CHECK (bg_status IN
                   ('pending','processing','done','failed')),
        bg_error   TEXT,
        use_cutout INTEGER NOT NULL DEFAULT 1,
        landmarks  TEXT,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX body_photo_bg_status ON body_photo (bg_status);
    """,
    # 3: item details (type, pattern, formality, warmth, layers) + detection
    """
    ALTER TABLE item ADD COLUMN type TEXT NOT NULL DEFAULT '';
    ALTER TABLE item ADD COLUMN pattern TEXT NOT NULL DEFAULT '';
    ALTER TABLE item ADD COLUMN formality INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE item ADD COLUMN warmth INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE item ADD COLUMN wear_base INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE item ADD COLUMN wear_mid INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE item ADD COLUMN wear_outer INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE item ADD COLUMN color_suggested TEXT NOT NULL DEFAULT '';
    ALTER TABLE item ADD COLUMN color_hex TEXT NOT NULL DEFAULT '';
    ALTER TABLE item ADD COLUMN type_suggestions TEXT;
    ALTER TABLE item ADD COLUMN analysis_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (analysis_status IN ('pending','processing','done','failed'));
    ALTER TABLE item ADD COLUMN details_confirmed INTEGER NOT NULL DEFAULT 0;
    UPDATE item SET wear_base = 1 WHERE category IN ('top', 'dress');
    UPDATE item SET wear_mid = 1 WHERE category = 'mid';
    UPDATE item SET wear_outer = 1 WHERE category = 'outer';
    CREATE INDEX item_analysis_status ON item (analysis_status);
    """,
    # 4: saved outfits and the wear log
    """
    CREATE TABLE outfit (
        id         INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL DEFAULT 1 REFERENCES profile (id),
        occasion   TEXT NOT NULL,
        weather    TEXT NOT NULL,
        rain       INTEGER NOT NULL DEFAULT 0,
        reason     TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE outfit_item (
        outfit_id INTEGER NOT NULL REFERENCES outfit (id) ON DELETE CASCADE,
        slot      TEXT NOT NULL CHECK (slot IN ('base','bottom','mid','outer','shoes')),
        item_id   INTEGER NOT NULL REFERENCES item (id) ON DELETE CASCADE,
        PRIMARY KEY (outfit_id, slot)
    );
    CREATE INDEX outfit_item_item ON outfit_item (item_id);
    -- One row per piece per wear; event_id groups the pieces worn together,
    -- so "worn in the last 7 days" still works after a saved outfit is deleted.
    CREATE TABLE wear_log (
        id         INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL DEFAULT 1 REFERENCES profile (id),
        event_id   TEXT NOT NULL,
        outfit_id  INTEGER REFERENCES outfit (id) ON DELETE SET NULL,
        item_id    INTEGER NOT NULL REFERENCES item (id) ON DELETE CASCADE,
        worn_on    TEXT NOT NULL
    );
    CREATE INDEX wear_log_item ON wear_log (item_id, worn_on);
    CREATE INDEX wear_log_event ON wear_log (event_id);
    """,
    # 5: style notes per profile (the existing closet stays profile 1)
    """
    ALTER TABLE profile ADD COLUMN favorite_colors TEXT NOT NULL DEFAULT '';
    ALTER TABLE profile ADD COLUMN avoid_colors TEXT NOT NULL DEFAULT '';
    ALTER TABLE profile ADD COLUMN preferred_formality INTEGER NOT NULL DEFAULT 0;
    CREATE INDEX outfit_profile ON outfit (profile_id);
    CREATE INDEX wear_log_profile ON wear_log (profile_id, worn_on);
    """,
    # 6: laundry, ratings, never-pair list, calendar plans, the day's weather
    """
    ALTER TABLE item ADD COLUMN laundry TEXT NOT NULL DEFAULT 'clean'
        CHECK (laundry IN ('clean', 'dirty'));
    -- thumbs up/down for a combination of pieces (items_key = sorted ids)
    CREATE TABLE rating (
        id         INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL REFERENCES profile (id),
        items_key  TEXT NOT NULL,
        value      INTEGER NOT NULL CHECK (value IN (-1, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        UNIQUE (profile_id, items_key)
    );
    CREATE TABLE never_pair (
        profile_id INTEGER NOT NULL REFERENCES profile (id),
        item_a     INTEGER NOT NULL REFERENCES item (id) ON DELETE CASCADE,
        item_b     INTEGER NOT NULL REFERENCES item (id) ON DELETE CASCADE,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (profile_id, item_a, item_b),
        CHECK (item_a < item_b)
    );
    CREATE TABLE plan (
        profile_id INTEGER NOT NULL REFERENCES profile (id),
        day        TEXT NOT NULL,
        outfit_id  INTEGER NOT NULL REFERENCES outfit (id) ON DELETE CASCADE,
        PRIMARY KEY (profile_id, day)
    );
    -- weather is the same for the whole household, tapped once a day
    CREATE TABLE day_weather (
        day     TEXT PRIMARY KEY,
        weather TEXT NOT NULL,
        rain    INTEGER NOT NULL DEFAULT 0
    );
    """,
]

SCHEMA_VERSION = len(MIGRATIONS)


def schema_version(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    row = conn.execute("SELECT value FROM app_meta WHERE key = 'schema_version'").fetchone()
    return int(row[0]) if row else 0


def migrate(conn):
    """Bring a database up to SCHEMA_VERSION. Returns the starting version."""
    start = schema_version(conn)
    if start > SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema {start} is newer than this app ({SCHEMA_VERSION})."
        )
    for version in range(start + 1, SCHEMA_VERSION + 1):
        conn.executescript(
            "BEGIN;\n"
            + MIGRATIONS[version - 1]
            + f"\nINSERT OR REPLACE INTO app_meta (key, value) "
            f"VALUES ('schema_version', '{version}');\nCOMMIT;"
        )
    return start


def connect(path):
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DB_PATH"])
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db(db_path: Path):
    # The web server and the background worker can start at the same moment;
    # the file lock keeps them from migrating at the same time.
    lock_path = db_path.with_name(".migrate.lock")
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        conn = sqlite3.connect(db_path, timeout=30)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            migrate(conn)
        finally:
            conn.close()


def init_app(app):
    init_db(app.config["DB_PATH"])
    app.teardown_appcontext(close_db)
