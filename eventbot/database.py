"""SQLite schema, upgrades and the DB helper; templates from templates.json."""
from __future__ import annotations

from .config import *  # noqa: F401,F403

# =========================================================================== #
# Database
# =========================================================================== #
SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id      INTEGER PRIMARY KEY,
    timezone      TEXT,
    manager_roles TEXT NOT NULL DEFAULT '[]',
    event_channels TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS events (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id         INTEGER NOT NULL,
    channel_id       INTEGER NOT NULL,
    message_id       INTEGER,
    creator_id       INTEGER NOT NULL,
    title            TEXT NOT NULL,
    description      TEXT,
    start_ts         INTEGER NOT NULL,
    end_ts           INTEGER NOT NULL,
    ping             TEXT,
    allowed_roles    TEXT NOT NULL DEFAULT '[]',
    reminder_min     INTEGER NOT NULL DEFAULT 15,
    reminded         INTEGER NOT NULL DEFAULT 0,
    status           TEXT NOT NULL DEFAULT 'draft',  -- draft | scheduled | open | closed | cancelled
    discord_event_id INTEGER,
    series_id        INTEGER,
    post_at          INTEGER,
    native           INTEGER NOT NULL DEFAULT 0,
    waitlist         INTEGER NOT NULL DEFAULT 1,
    created_at       INTEGER,
    thread_id        INTEGER,
    needs_time       INTEGER NOT NULL DEFAULT 0,
    creator_name     TEXT,
    remind_target    TEXT NOT NULL DEFAULT 'signups',
    no_end           INTEGER NOT NULL DEFAULT 0,
    color            INTEGER,
    image_url        TEXT,
    attendee_role    INTEGER
);
CREATE TABLE IF NOT EXISTS role_grants (
    event_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    role_id  INTEGER NOT NULL,
    PRIMARY KEY (event_id, user_id)
);
CREATE TABLE IF NOT EXISTS slots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    name        TEXT NOT NULL,
    emoji       TEXT,
    max         INTEGER NOT NULL DEFAULT 0,
    roles       TEXT NOT NULL DEFAULT '[]',
    role_limits TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS signups (
    event_id     INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    user_id      INTEGER NOT NULL,
    slot_id      INTEGER NOT NULL REFERENCES slots(id) ON DELETE CASCADE,
    display_name TEXT NOT NULL,
    joined_at    REAL NOT NULL,
    roles        TEXT NOT NULL DEFAULT '[]',
    waitlisted   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (event_id, user_id)
);
CREATE TABLE IF NOT EXISTS templates (
    guild_id INTEGER NOT NULL,
    name     TEXT NOT NULL,
    data     TEXT NOT NULL,
    PRIMARY KEY (guild_id, name)
);
CREATE TABLE IF NOT EXISTS series (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id       INTEGER NOT NULL,
    repeat         TEXT NOT NULL,
    days           TEXT NOT NULL DEFAULT '[]',
    anchor_dom     INTEGER,
    post_ahead_min INTEGER,
    next_start_ts  INTEGER NOT NULL,
    last_event_id  INTEGER,
    until_ts       INTEGER,
    active         INTEGER NOT NULL DEFAULT 1
);
"""

# Upgrade databases created by older versions of this bot.
MIGRATIONS = [
    ("events", "delete_after_min", "INTEGER"),  # legacy per-event setting; cleanup now uses guild_settings
    ("guild_settings", "auto_delete_enabled", "INTEGER NOT NULL DEFAULT 0"),
    ("guild_settings", "delete_after_min", "INTEGER"),
    ("guild_settings", "no_end_delete_after_min", "INTEGER DEFAULT 120"),
    ("guild_settings", "event_channels", "TEXT NOT NULL DEFAULT '[]'"),
    ("slots", "role_limits", "TEXT NOT NULL DEFAULT '{}'"),
    ("signups", "roles", "TEXT NOT NULL DEFAULT '[]'"),
    ("signups", "waitlisted", "INTEGER NOT NULL DEFAULT 0"),
    ("signups", "waitlist_seq", "INTEGER"),
    ("events", "series_id", "INTEGER"),
    ("series", "post_after_min", "INTEGER"),
    ("series", "skip_ts", "TEXT NOT NULL DEFAULT '[]'"),      # cancelled upcoming dates (start timestamps)                  # repeats: post N min after the previous one ends
    ("events", "post_at", "INTEGER"),
    ("events", "native", "INTEGER NOT NULL DEFAULT 0"),
    ("events", "waitlist", "INTEGER NOT NULL DEFAULT 1"),
    ("events", "created_at", "INTEGER"),
    ("events", "thread_id", "INTEGER"),
    ("events", "needs_time", "INTEGER NOT NULL DEFAULT 0"),
    ("events", "creator_name", "TEXT"),
    ("events", "remind_target", "TEXT NOT NULL DEFAULT 'signups'"),  # signups | everyone | here | roles
    ("events", "no_end", "INTEGER NOT NULL DEFAULT 0"),       # no end time shown (signups close 2h after start)
    ("events", "color", "INTEGER"),
    ("events", "image_url", "TEXT"),
    ("events", "attendee_role", "INTEGER"),
    ("events", "info", "TEXT"),
    ("events", "ended", "INTEGER NOT NULL DEFAULT 0"),
    ("events", "no_signup", "INTEGER NOT NULL DEFAULT 0"),
    ("events", "edit_of", "INTEGER"),                          # unsaved working copy of this event (status 'edit')
    ("slots", "src_slot_id", "INTEGER"),                       # working-copy slot -> the real slot it edits
    ("series", "shadow", "INTEGER NOT NULL DEFAULT 0"),       # unsaved working copy of a repeat schedule
    ("series", "setup", "TEXT"),                               # JSON setup new repeats are made from    # announcement: no signup buttons        # end time passed (signups stay open)                               # "Server: …" lines shown at the top of the post                   # role given to everyone with a spot                       # shown as "Created by …"               # draft whose time isn't set yet                       # reminder thread under the post
]


OFFSET_RE = re.compile(r"^(?:utc|gmt)?\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?$", re.I)


def normalize_tz(name: str) -> str:
    """'Asia/Manila', 'GMT+8', 'UTC-5', '+8' -> a valid IANA key. Raises UserError."""
    n = (name or "").strip()
    if n.lower() in ("utc", "gmt", "z", "+0", "-0"):
        return "UTC"
    if m := OFFSET_RE.match(n):
        hours, mins = int(m[2]), int(m[3] or 0)
        if mins:
            raise UserError("Half-hour offsets need a city name instead, e.g. `Asia/Kolkata` for GMT+5:30.")
        if hours > 14:
            raise UserError(f"`{n}` isn't a real offset (GMT-12 to GMT+14).")
        # IANA's Etc/ zones use the opposite sign: Etc/GMT-8 means GMT+8
        return "UTC" if hours == 0 else f"Etc/GMT{'-' if m[1] == '+' else '+'}{hours}"
    try:
        ZoneInfo(n)
    except (ZoneInfoNotFoundError, ValueError):
        raise UserError(f"Unknown timezone `{n}`. Use a city like `Asia/Manila`, or an offset like `GMT+8`.")
    return n


def tz_label(key: str) -> str:
    """Friendly name: Etc/GMT-8 -> GMT+8 (fixed offset)."""
    if m := re.fullmatch(r"Etc/GMT([+-])(\d+)", key):
        return f"GMT{'+' if m[1] == '-' else '-'}{m[2]} (fixed, no daylight saving)"
    return key


class DB:
    def __init__(self, path: str):
        self.c = sqlite3.connect(path)
        self.c.row_factory = sqlite3.Row
        register_audit_functions(self.c)
        register_roster_functions(self.c)
        self.c.execute("PRAGMA foreign_keys = ON")
        self.c.executescript(SCHEMA)
        for table, col, decl in MIGRATIONS:
            have = {r["name"] for r in self.c.execute(f"PRAGMA table_info({table})")}
            if col not in have:
                self.c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        # v2 stored "post later" events as open + no message
        self.c.execute("UPDATE events SET status='scheduled' WHERE status='open' AND message_id IS NULL AND post_at IS NOT NULL")
        sequence = self.c.execute("SELECT COALESCE(MAX(waitlist_seq),0) FROM signups").fetchone()[0]
        for row in self.c.execute("SELECT event_id,user_id FROM signups WHERE waitlisted=1 AND waitlist_seq IS NULL "
                                  "ORDER BY joined_at,rowid").fetchall():
            sequence += 1
            self.c.execute("UPDATE signups SET waitlist_seq=? WHERE event_id=? AND user_id=?", (sequence, *row))
        self.c.execute("CREATE INDEX IF NOT EXISTS signups_slot_queue "
                       "ON signups(slot_id,waitlisted,waitlist_seq,joined_at)")
        self.c.execute("CREATE INDEX IF NOT EXISTS events_status_start ON events(status,start_ts)")
        self.c.commit()

        install_audit(self.c)
        install_rosters(self.c)
        capture_started_rosters(self.c)

    def all(self, sql, *a):
        return self.c.execute(sql, a).fetchall()

    def one(self, sql, *a):
        return self.c.execute(sql, a).fetchone()

    def run(self, sql, *a):
        cur = self.c.execute(sql, a)
        self.c.commit()
        return cur.lastrowid

    # settings
    def _ensure_guild(self, gid):
        self.run("INSERT OR IGNORE INTO guild_settings (guild_id) VALUES (?)", gid)

    def tz(self, gid) -> ZoneInfo:
        row = self.one("SELECT timezone FROM guild_settings WHERE guild_id=?", gid)
        try:
            return ZoneInfo(normalize_tz((row and row["timezone"]) or DEFAULT_TZ))
        except (UserError, ZoneInfoNotFoundError):
            return ZoneInfo("UTC")

    def set_tz(self, gid, name):
        self._ensure_guild(gid)
        self.run("UPDATE guild_settings SET timezone=? WHERE guild_id=?", name, gid)

    def cleanup_settings(self, gid) -> dict:
        row = self.one("SELECT auto_delete_enabled, delete_after_min, no_end_delete_after_min "
                       "FROM guild_settings WHERE guild_id=?", gid)
        return dict(row) if row else dict(auto_delete_enabled=0, delete_after_min=None, no_end_delete_after_min=120)

    def set_cleanup(self, gid, *, enabled, after_end, after_start):
        if any(value is not None and (not isinstance(value, int) or value < 0) for value in (after_end, after_start)):
            raise UserError("Auto-delete delays must be non-negative durations or off.")
        self._ensure_guild(gid)
        self.run("UPDATE guild_settings SET auto_delete_enabled=?, delete_after_min=?, no_end_delete_after_min=? "
                 "WHERE guild_id=?", int(bool(enabled)), after_end, after_start, gid)

    def manager_roles(self, gid) -> list[int]:
        row = self.one("SELECT manager_roles FROM guild_settings WHERE guild_id=?", gid)
        return json.loads(row["manager_roles"]) if row else []

    def set_manager_roles(self, gid, roles):
        self._ensure_guild(gid)
        self.run("UPDATE guild_settings SET manager_roles=? WHERE guild_id=?", json.dumps(roles), gid)

    def event_channels(self, gid) -> list[int]:
        row = self.one("SELECT event_channels FROM guild_settings WHERE guild_id=?", gid)
        return json.loads(row["event_channels"]) if row else []

    def set_event_channels(self, gid, chans):
        self._ensure_guild(gid)
        self.run("UPDATE guild_settings SET event_channels=? WHERE guild_id=?", json.dumps(chans), gid)

    # events
    def event(self, eid):
        return self.one("SELECT * FROM events WHERE id=?", eid)

    def update_event(self, eid, **f):
        if f:
            self.run(f"UPDATE events SET {', '.join(k + '=?' for k in f)} WHERE id=?", *f.values(), eid)

    def slots(self, eid):
        return self.all("SELECT * FROM slots WHERE event_id=? ORDER BY position, id", eid)

    def slot(self, sid):
        return self.one("SELECT * FROM slots WHERE id=?", sid)

    def update_slot(self, sid, **f):
        if f:
            self.run(f"UPDATE slots SET {', '.join(k + '=?' for k in f)} WHERE id=?", *f.values(), sid)

    def add_slot(self, eid, name, emoji, max_, roles=(), role_limits=None):
        pos = self.one("SELECT COALESCE(MAX(position), -1) + 1 AS p FROM slots WHERE event_id=?", eid)["p"]
        return self.run(
            "INSERT INTO slots (event_id, position, name, emoji, max, roles, role_limits) VALUES (?,?,?,?,?,?,?)",
            eid, pos, name, emoji, max_, json.dumps(list(roles)),
            json.dumps({str(k): v for k, v in (role_limits or {}).items()}),
        )

    def signups(self, eid):
        return self.all("SELECT * FROM signups WHERE event_id=? ORDER BY waitlisted, joined_at", eid)

    def signup(self, eid, uid):
        return self.one("SELECT * FROM signups WHERE event_id=? AND user_id=?", eid, uid)

    def confirmed(self, sid):
        return self.all("SELECT * FROM signups WHERE slot_id=? AND waitlisted=0 ORDER BY joined_at", sid)

    def waitlist(self, sid):
        return self.all("SELECT * FROM signups WHERE slot_id=? AND waitlisted=1 ORDER BY waitlist_seq, joined_at, rowid", sid)

    def put_signup(self, eid, uid, sid, name, roles=(), waitlisted=False):
        seq = self.one("SELECT COALESCE(MAX(waitlist_seq),0)+1 AS next FROM signups WHERE event_id=?", eid)["next"] if waitlisted else None
        self.run(
            """INSERT INTO signups (event_id, user_id, slot_id, display_name, joined_at, roles, waitlisted, waitlist_seq)
               VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(event_id, user_id) DO UPDATE SET
               slot_id=excluded.slot_id, display_name=excluded.display_name, joined_at=excluded.joined_at,
               roles=excluded.roles, waitlisted=excluded.waitlisted, waitlist_seq=excluded.waitlist_seq""",
            eid, uid, sid, name, time.time(), json.dumps(list(roles)), int(waitlisted), seq,
        )

    def remove_signup(self, eid, uid):
        self.run("DELETE FROM signups WHERE event_id=? AND user_id=?", eid, uid)

    # series
    def series(self, sid):
        return self.one("SELECT * FROM series WHERE id=?", sid) if sid else None

    def update_series(self, sid, **f):
        if f:
            self.run(f"UPDATE series SET {', '.join(k + '=?' for k in f)} WHERE id=?", *f.values(), sid)

    # templates
    def guild_templates(self, gid) -> dict[str, dict]:
        return {r["name"]: json.loads(r["data"]) for r in self.all("SELECT * FROM templates WHERE guild_id=?", gid)}

    def save_template(self, gid, name, data):
        self.run("INSERT OR REPLACE INTO templates (guild_id, name, data) VALUES (?,?,?)", gid, name, json.dumps(data))

    def delete_template(self, gid, name):
        self.run("DELETE FROM templates WHERE guild_id=? AND name=?", gid, name)


db = DB(DB_PATH)


def load_builtin_templates() -> dict[str, dict]:
    """Your own templates.json if it exists, otherwise the bundled templates.default.json."""
    for path in (TEMPLATES_PATH, str(BASE / "templates.default.json")):
        try:
            with open(path, encoding="utf-8") as f:
                templates = json.load(f)
        except FileNotFoundError:
            continue
        log.info("Templates loaded from %s: %s", Path(path).name, ", ".join(templates) or "none")
        return templates
    return {}


BUILTIN_TEMPLATES = load_builtin_templates()


def all_templates(gid) -> dict[str, dict]:
    """Templates from templates.json plus the ones saved on this server (a saved one wins on a name clash).
    Deleting a templates.json template stores a hidden marker so it stays gone for this server."""
    t = dict(BUILTIN_TEMPLATES)
    t.update(db.guild_templates(gid))
    return {k: v for k, v in t.items() if not v.get("_deleted")}


def default_template(gid) -> Optional[str]:
    """The template /event-create uses when none is picked: one marked "default": true, else the first."""
    templates = all_templates(gid)
    marked = [name for name, t in templates.items() if t.get("default")]
    if marked:
        return marked[0]
    return next(iter(templates), None)


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
