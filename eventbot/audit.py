"""Persistent event history. SQLite triggers keep each change and its audit entry atomic."""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar

_actor = ContextVar("event_audit_actor", default=(None, "Bot / system", "system"))
_enabled = ContextVar("event_audit_enabled", default=True)


@contextmanager
def audit_actor(user_id, name, kind="manager"):
    token = _actor.set((user_id, str(name), kind))
    try:
        yield
    finally:
        _actor.reset(token)


@contextmanager
def without_audit():
    token = _enabled.set(False)
    try:
        yield
    finally:
        _enabled.reset(token)


EVENT_FIELDS = (
    "title", "description", "info", "start_ts", "end_ts", "post_at", "status",
    "channel_id", "message_id", "thread_id", "discord_event_id", "series_id", "ping", "allowed_roles", "reminder_min",
    "remind_target", "native", "waitlist", "no_end", "needs_time", "no_signup",
    "color", "image_url", "attendee_role",
)
SLOT_FIELDS = ("name", "emoji", "max", "position", "roles", "role_limits")
SIGNUP_FIELDS = ("user_id", "display_name", "slot_id", "waitlisted")
SERIES_FIELDS = (
    "repeat", "days", "post_ahead_min", "post_after_min", "next_start_ts", "until_ts", "active", "skip_ts",
)
SETTINGS_FIELDS = ("timezone", "manager_roles", "event_channels", "auto_delete_enabled",
                   "delete_after_min", "no_end_delete_after_min")


def register_audit_functions(conn: sqlite3.Connection):
    conn.create_function("audit_actor_id", 0, lambda: _actor.get()[0])
    conn.create_function("audit_actor_name", 0, lambda: _actor.get()[1])
    conn.create_function("audit_actor_kind", 0, lambda: _actor.get()[2])
    conn.create_function("audit_enabled", 0, lambda: int(_enabled.get()))


def install_audit(conn: sqlite3.Connection):
    register_audit_functions(conn)
    # Do not cascade: history must survive a deleted event, slot or series.
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS event_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            event_id INTEGER,
            series_id INTEGER,
            event_title TEXT,
            actor_id INTEGER,
            actor_name TEXT NOT NULL,
            actor_kind TEXT NOT NULL,
            action TEXT NOT NULL,
            before_json TEXT,
            after_json TEXT,
            created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS event_audit_event ON event_audit(guild_id, event_id, id DESC);
        CREATE INDEX IF NOT EXISTS event_audit_series ON event_audit(guild_id, series_id, id DESC);
        CREATE INDEX IF NOT EXISTS event_audit_guild ON event_audit(guild_id, id DESC);
    """)

    for table, wanted, label in (
        ("events", EVENT_FIELDS, "Event"), ("slots", SLOT_FIELDS, "Slot"),
        ("signups", SIGNUP_FIELDS, "Attendee"), ("series", SERIES_FIELDS, "Repeat schedule"),
        ("guild_settings", SETTINGS_FIELDS, "Server settings"),
    ):
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        fields = [key for key in wanted if key in columns]
        if not fields:
            continue

        def snapshot(ref):
            pairs = [f"'{key}', {ref}.{key}" for key in fields]
            if table == "signups":
                pairs.append(f"'slot_name', (SELECT name FROM slots WHERE id={ref}.slot_id)")
            return "json_object(" + ", ".join(pairs) + ")"

        for operation, verb in (("INSERT", "created"), ("UPDATE", "updated"), ("DELETE", "deleted")):
            ref = "OLD" if operation == "DELETE" else "NEW"
            guard = "audit_enabled()"
            if table == "events":
                gid, eid, sid, title = (f"{ref}.{key}" for key in ("guild_id", "id", "series_id", "title"))
                guard += f" AND {ref}.status NOT IN ('tpl','edit')"
                if operation == "UPDATE":
                    guard += " AND OLD.status NOT IN ('tpl','edit')"
            elif table == "series":
                gid, eid, sid, title = f"{ref}.guild_id", "NULL", f"{ref}.id", "NULL"
                if "shadow" in columns:  # unsaved panel copies are not history
                    guard += f" AND {ref}.shadow = 0"
            elif table == "guild_settings":
                gid, eid, sid, title = f"{ref}.guild_id", "NULL", "NULL", "NULL"
            else:
                eid = f"{ref}.event_id"
                gid = f"(SELECT guild_id FROM events WHERE id={eid})"
                sid = f"(SELECT series_id FROM events WHERE id={eid})"
                title = f"(SELECT title FROM events WHERE id={eid})"
                guard += f" AND EXISTS (SELECT 1 FROM events WHERE id={eid} AND status NOT IN ('tpl','edit'))"
                if table == "signups":
                    # This is a manager action history, not a log of every signup click.
                    guard += " AND audit_actor_kind() = 'manager'"
            if operation == "UPDATE":
                guard += " AND (" + " OR ".join(f"OLD.{key} IS NOT NEW.{key}" for key in fields) + ")"
            before = "NULL" if operation == "INSERT" else snapshot("OLD")
            after = "NULL" if operation == "DELETE" else snapshot("NEW")
            trigger = f"event_history_{table}_{operation.lower()}"
            # BEFORE DELETE retains names and membership before cascading child removal.
            timing = "BEFORE" if operation == "DELETE" else "AFTER"
            conn.executescript(f"""
                DROP TRIGGER IF EXISTS {trigger};
                CREATE TRIGGER {trigger} {timing} {operation} ON {table}
                WHEN {guard}
                BEGIN
                    INSERT INTO event_audit
                    (guild_id, event_id, series_id, event_title, actor_id, actor_name, actor_kind,
                     action, before_json, after_json, created_at)
                    VALUES ({gid}, {eid}, {sid}, {title}, audit_actor_id(), audit_actor_name(),
                            audit_actor_kind(), '{label} {verb}', {before}, {after},
                            CAST(strftime('%s', 'now') AS INTEGER));
                END;
            """)
    conn.commit()


def record_audit(conn, event, action, details):
    """Add a higher-level action inside the caller's transaction (e.g. cloning)."""
    user_id, name, kind = _actor.get()
    conn.execute("""INSERT INTO event_audit
        (guild_id, event_id, series_id, event_title, actor_id, actor_name, actor_kind,
         action, before_json, after_json, created_at) VALUES (?,?,?,?,?,?,?,?,NULL,?,?)""",
        (event["guild_id"], event["id"], event["series_id"], event["title"], user_id, name, kind,
         action, json.dumps(details, ensure_ascii=False), int(time.time())))


def history_event(conn, guild_id, event_id):
    """Resolve within the server, including events that have since been deleted."""
    event = conn.execute("SELECT * FROM events WHERE guild_id=? AND id=? AND status!='tpl'",
                         (guild_id, event_id)).fetchone()
    if event:
        return dict(event)
    last = conn.execute("SELECT * FROM event_audit WHERE guild_id=? AND event_id=? ORDER BY id DESC LIMIT 1",
                        (guild_id, event_id)).fetchone()
    if last:
        return dict(id=event_id, guild_id=guild_id, title=last["event_title"], series_id=last["series_id"], deleted=True)
    return None


def read_history(conn, guild_id, event_id=None, *, page=0, page_size=5, max_id=None):
    if event_id is None:
        event = dict(guild_id=guild_id, title="Server event history")
        where, args = "guild_id=?", [guild_id]
    else:
        event = history_event(conn, guild_id, event_id)
        if not event:
            return None, [], 0
        # Keep earlier schedule history visible if an event is later detached from its series.
        where = """guild_id=? AND (event_id=? OR (event_id IS NULL AND series_id IN (
            SELECT ? UNION SELECT series_id FROM event_audit WHERE guild_id=? AND event_id=?
            UNION SELECT json_extract(before_json, '$.series_id') FROM event_audit WHERE guild_id=? AND event_id=?
        )))"""
        args = [guild_id, event_id, event["series_id"], guild_id, event_id, guild_id, event_id]
    if max_id is not None:
        where += " AND id<=?"
        args.append(max_id)
    total = conn.execute(f"SELECT COUNT(*) FROM event_audit WHERE {where}", args).fetchone()[0]
    rows = conn.execute(f"SELECT * FROM event_audit WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                        (*args, page_size, max(0, page) * page_size)).fetchall()
    return event, rows, total
