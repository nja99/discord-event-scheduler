"""Freeze each event's roster at its start, before later edits can change the record."""
from __future__ import annotations
import time


def register_roster_functions(conn):
    conn.create_function("roster_now", 0, lambda: int(time.time()))


def _capture_sql(event_id):
    return f"""
        INSERT INTO event_start_rosters
            (event_id, guild_id, title, start_ts, end_ts, no_end, captured_at)
        SELECT id, guild_id, title, start_ts, end_ts, no_end, roster_now()
        FROM events WHERE id={event_id} AND status IN ('open','closed','cancelled') AND needs_time=0
          AND start_ts <= roster_now()
          AND start_ts >= (SELECT started_at FROM roster_tracking WHERE id=1)
          AND NOT EXISTS (SELECT 1 FROM event_start_rosters r WHERE r.event_id=events.id);
        INSERT INTO event_start_members
            (event_id, user_id, display_name, slot_name, signed_up_at)
        SELECT s.event_id, s.user_id, s.display_name, sl.name, s.joined_at
        FROM signups s JOIN slots sl ON sl.id=s.slot_id
        JOIN event_start_rosters r ON r.event_id=s.event_id
        WHERE s.event_id={event_id} AND s.waitlisted=0 AND r.sealed=0
          AND EXISTS (SELECT 1 FROM events e WHERE e.id=s.event_id AND e.status IN ('open','closed'))
          AND NOT EXISTS (SELECT 1 FROM event_start_members m WHERE m.event_id=s.event_id AND m.user_id=s.user_id);
        UPDATE event_start_rosters SET sealed=1 WHERE event_id={event_id} AND sealed=0;
    """


def install_rosters(conn):
    register_roster_functions(conn)
    # No cascading foreign keys: activity snapshots survive event/post deletion.
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS roster_tracking (
            id INTEGER PRIMARY KEY CHECK (id=1), started_at INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO roster_tracking VALUES (1, roster_now());
        CREATE TABLE IF NOT EXISTS event_start_rosters (
            event_id INTEGER PRIMARY KEY, guild_id INTEGER NOT NULL, title TEXT NOT NULL,
            start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL, no_end INTEGER NOT NULL,
            captured_at INTEGER NOT NULL, sealed INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS event_start_rosters_guild ON event_start_rosters(guild_id, start_ts);
        CREATE TABLE IF NOT EXISTS event_start_members (
            event_id INTEGER NOT NULL, user_id INTEGER NOT NULL, display_name TEXT NOT NULL,
            slot_name TEXT NOT NULL, signed_up_at REAL NOT NULL,
            PRIMARY KEY (event_id, user_id)
        );
    """)
    # SQL triggers run in the same transaction as the change. A leave, late join, slot edit,
    # or cancellation after the start cannot race the periodic capture and rewrite history.
    for table, field in (("events", "id"), ("slots", "event_id"), ("signups", "event_id")):
        for operation in ("INSERT", "UPDATE", "DELETE"):
            ref = "NEW" if operation == "INSERT" else "OLD"
            timing = "AFTER" if table == "events" and operation == "INSERT" else "BEFORE"
            name = f"capture_roster_{table}_{operation.lower()}"
            conn.executescript(f"""
                DROP TRIGGER IF EXISTS {name};
                CREATE TRIGGER {name} {timing} {operation} ON {table}
                BEGIN {_capture_sql(f'{ref}.{field}')} END;
            """)
    conn.executescript(f"""
        DROP TRIGGER IF EXISTS capture_roster_event_opened;
        CREATE TRIGGER capture_roster_event_opened AFTER UPDATE ON events
        BEGIN {_capture_sql('NEW.id')} END;
    """)
    conn.commit()


def capture_started_rosters(conn):
    ids = conn.execute("""SELECT id FROM events WHERE status IN ('open','closed','cancelled') AND needs_time=0
        AND start_ts <= roster_now()
        AND start_ts >= (SELECT started_at FROM roster_tracking WHERE id=1)
        AND id NOT IN (SELECT event_id FROM event_start_rosters WHERE sealed=1)""").fetchall()
    for row in ids:
        # One script transaction also seals empty rosters, so late joins remain excluded.
        conn.execute("SAVEPOINT capture_start_roster")
        try:
            for statement in _capture_sql(int(row[0])).split(";"):
                if statement.strip():
                    conn.execute(statement)
            conn.execute("RELEASE capture_start_roster")
        except Exception:
            conn.execute("ROLLBACK TO capture_start_roster")
            conn.execute("RELEASE capture_start_roster")
            raise


def read_start_rosters(conn, guild_id, event_id=None):
    where, args = "r.guild_id=? AND r.sealed=1", [guild_id]
    if event_id is not None:
        where += " AND r.event_id=?"
        args.append(event_id)
    return conn.execute(f"""SELECT r.event_id, r.title, r.start_ts, r.end_ts, r.no_end, r.captured_at,
                            m.user_id, m.display_name, m.slot_name, m.signed_up_at
                            FROM event_start_rosters r JOIN event_start_members m ON m.event_id=r.event_id
                            WHERE {where} ORDER BY r.start_ts, r.event_id, m.slot_name, m.signed_up_at, m.user_id""", args).fetchall()
