"""Unsaved edits: panels edit a hidden copy of a live event; Save applies it (this / future / all)."""
from __future__ import annotations

from .schedule import *  # noqa: F401,F403

# =========================================================================== #
# Unsaved edits: a manager's panel edits a hidden working copy of a live event.
# Nothing public changes until Save, which applies the copy to this event, to this
# and future events, or to the whole series.
# =========================================================================== #
STAGED_FIELDS = (
    "title", "description", "info", "start_ts", "end_ts", "no_end", "needs_time", "post_at", "channel_id", "ping",
    "allowed_roles", "reminder_min", "remind_target", "native", "waitlist", "no_signup", "color", "image_url",
    "attendee_role",
)
# Settings that other occurrences of a series take over (each keeps its own date).
SHARED_FIELDS = (
    "title", "description", "info", "channel_id", "ping", "allowed_roles", "reminder_min", "remind_target", "native",
    "waitlist", "no_signup", "color", "image_url", "attendee_role", "no_end",
)
SLOT_FIELDS_STAGED = ("name", "emoji", "max", "roles", "role_limits")
SERIES_STAGED = ("repeat", "days", "anchor_dom", "post_ahead_min", "post_after_min", "until_ts", "active")
SERIES_COPY = ("guild_id", "repeat", "days", "anchor_dom", "post_ahead_min", "post_after_min", "next_start_ts",
               "last_event_id", "until_ts", "active", "skip_ts", "setup")
SCOPES = {"this": "This event only", "future": "This and future events", "all": "All events in the series"}




def begin_edit(eid: int) -> tuple[int, dict]:
    """Copy a live event (and its repeat schedule) into a hidden working copy. Returns (copy id, baseline)."""
    ev = db.event(eid)
    ser = db.series(ev["series_id"])
    base = {"event": dict(ev), "slots": [dict(s) for s in db.slots(eid)], "series": dict(ser) if ser else None}
    with db.c:
        shadow_ser = None
        if ser:
            cols = [c for c in SERIES_COPY]
            shadow_ser = db.c.execute(
                f"INSERT INTO series ({', '.join(cols)}, shadow) VALUES ({', '.join('?' for _ in cols)}, 1)",
                tuple(ser[c] for c in cols)).lastrowid
        cols = STAGED_FIELDS + ("guild_id", "creator_id", "creator_name", "reminded", "ended")
        copy = db.c.execute(
            f"INSERT INTO events ({', '.join(cols)}, status, edit_of, series_id, created_at) "
            f"VALUES ({', '.join('?' for _ in cols)}, 'edit', ?, ?, ?)",
            (*(ev[c] for c in cols), eid, shadow_ser, int(time.time()))).lastrowid
        for s in db.slots(eid):
            db.c.execute("INSERT INTO slots (event_id, position, name, emoji, max, roles, role_limits, src_slot_id) "
                         "VALUES (?,?,?,?,?,?,?,?)",
                         (copy, s["position"], s["name"], s["emoji"], s["max"], s["roles"], s["role_limits"], s["id"]))
    return copy, base


def discard_edit(copy_id: Optional[int]):
    """Throw away a working copy (unsaved changes)."""
    if not copy_id:
        return
    row = db.one("SELECT series_id FROM events WHERE id=? AND status='edit'", copy_id)
    if not row:
        return
    with db.c:
        db.c.execute("DELETE FROM events WHERE id=? AND status='edit'", (copy_id,))
        if row["series_id"]:
            db.c.execute("DELETE FROM series WHERE id=? AND shadow=1", (row["series_id"],))


def drop_stale_edits(before_ts: int):
    for r in db.all("SELECT id FROM events WHERE status='edit' AND created_at < ?", before_ts):
        discard_edit(r["id"])
    db.run("DELETE FROM series WHERE shadow=1 AND id NOT IN "
           "(SELECT series_id FROM events WHERE status='edit' AND series_id IS NOT NULL)")


def staged_changes(copy_id: int, base: dict) -> dict:
    """What the working copy changes compared with the event as it was when the panel opened."""
    cp = db.event(copy_id)
    b = base["event"]
    fields = {k: cp[k] for k in STAGED_FIELDS if cp[k] != b[k]}
    if not cp["no_end"] and b["no_end"] and "end_ts" not in fields:
        fields["end_ts"] = cp["end_ts"]
    bslots = {s["id"]: s for s in base["slots"]}
    rows = db.slots(copy_id)
    updated, added, kept = {}, [], []
    for s in rows:
        src = s["src_slot_id"]
        if src in bslots and src not in kept:
            kept.append(src)
            diff = {k: s[k] for k in SLOT_FIELDS_STAGED if s[k] != bslots[src][k]}
            if diff:
                updated[src] = diff
        else:
            added.append(dict(s))
    removed = [s for i, s in bslots.items() if i not in kept]
    old_order = [s["id"] for s in base["slots"] if s["id"] in kept]
    reordered = old_order != kept
    ser, bser = db.series(cp["series_id"]), base["series"]
    is_draft = b["status"] == "draft"
    removed_series = False
    if ser is None:
        series = {}
        if bser and is_draft:
            removed_series = True           # a draft set back to one time drops its schedule
        elif bser and bser["active"]:
            series = {"active": 0}
    elif bser is None:
        series = {k: ser[k] for k in SERIES_STAGED} if (ser["active"] or is_draft) else {}
    else:
        series = {k: ser[k] for k in SERIES_STAGED if ser[k] != bser[k]}
    return dict(fields=fields, slot_updates=updated, slot_added=added, slot_removed=removed,
                reordered=reordered or bool(added), new_order=[dict(s) for s in rows], series=series,
                series_new=bser is None and bool(series), series_removed=removed_series)


def has_changes(ch: dict) -> bool:
    return bool(ch["fields"] or ch["slot_updates"] or ch["slot_added"] or ch["slot_removed"] or ch["reordered"]
                or ch["series"] or ch.get("series_removed"))


def with_clock(ts: int, clock_from: int, tz: ZoneInfo) -> int:
    """ts's date at clock_from's local time of day."""
    d, c = datetime.fromtimestamp(ts, tz), datetime.fromtimestamp(clock_from, tz)
    return int(datetime(d.year, d.month, d.day, c.hour, c.minute, tzinfo=tz).timestamp())


def series_setup(ev, slots) -> dict:
    return {"fields": {k: ev[k] for k in SHARED_FIELDS}, "duration": ev["end_ts"] - ev["start_ts"],
            "slots": [{k: s[k] for k in SLOT_FIELDS_STAGED} for s in slots]}


def _apply_slots(eid: int, ch: dict, mapping: dict[int, int]):
    """Apply slot edits to event `eid`. mapping: baseline slot id -> that event's slot id."""
    for src, diff in ch["slot_updates"].items():
        if src in mapping:
            db.c.execute(f"UPDATE slots SET {', '.join(k + '=?' for k in diff)} WHERE id=?",
                         (*diff.values(), mapping[src]))
    for s in ch["slot_removed"]:
        if s["id"] in mapping:
            db.c.execute("DELETE FROM slots WHERE id=?", (mapping.pop(s["id"]),))
    if not ch["reordered"]:
        return
    added = {s["id"] for s in ch["slot_added"]}
    order: list[int] = []
    for s in ch["new_order"]:
        if s["id"] in added:
            order.append(db.c.execute(
                "INSERT INTO slots (event_id, position, name, emoji, max, roles, role_limits) VALUES (?,?,?,?,?,?,?)",
                (eid, 0, s["name"], s["emoji"], s["max"], s["roles"], s["role_limits"])).lastrowid)
        elif s["src_slot_id"] in mapping and mapping[s["src_slot_id"]] not in order:
            order.append(mapping[s["src_slot_id"]])
    rest = [r["id"] for r in db.slots(eid) if r["id"] not in order]  # slots only that occurrence has
    for pos, sid in enumerate(order + rest):
        db.c.execute("UPDATE slots SET position=? WHERE id=?", (pos, sid))


def _slot_mapping(base_slots: list, target_slots: list) -> dict[int, int]:
    """Match the edited event's slots to another occurrence's slots: by name, then by position."""
    mapping, used = {}, set()
    for i, b in enumerate(base_slots):
        m = next((t for t in target_slots if t["id"] not in used and t["name"] == b["name"]), None)
        if m is None and i < len(target_slots) and target_slots[i]["id"] not in used:
            m = target_slots[i]
        if m is not None:
            mapping[b["id"]] = m["id"]
            used.add(m["id"])
    return mapping


def commit_edit(copy_id: int, base: dict, scope: str = "this") -> dict:
    """Save a working copy. scope: 'this' | 'future' | 'all' (the last two only matter for a repeating event).
    Returns what changed so the caller can update Discord: {"events": [ids], "moved": {id: old channel},
    "retimed": [ids], "renamed": [ids], "main": id}."""
    ch = staged_changes(copy_id, base)
    b = base["event"]
    eid = b["id"]
    ev = db.event(eid)
    if not ev:
        raise UserError("This event was deleted while you were editing it.")
    tz = db.tz(ev["guild_id"])
    now = int(time.time())
    real_ser = db.series(ev["series_id"])
    in_series = bool(real_ser and real_ser["active"])
    if not in_series:
        scope = "future"  # not repeating (yet): a new or restarted schedule simply follows this event
    out = {"events": [eid], "moved": {}, "retimed": [], "renamed": [], "main": eid, "scope": scope}

    def event_updates(row, fields):
        f = dict(fields)
        if "start_ts" in f or "reminder_min" in f:
            f["reminded"] = 0
        if f.get("end_ts", row["end_ts"]) > now:
            f["ended"] = 0
            if row["status"] == "closed":
                f["status"] = "open"
        return f

    with db.c:
        # 1. this event
        fields = event_updates(ev, ch["fields"])
        if fields:
            db.c.execute(f"UPDATE events SET {', '.join(k + '=?' for k in fields)} WHERE id=?", (*fields.values(), eid))
        _apply_slots(eid, ch, {s["id"]: s["id"] for s in base["slots"] if db.slot(s["id"])})
        if "channel_id" in ch["fields"] and ev["message_id"]:
            out["moved"][eid] = ev["channel_id"]
        if "start_ts" in ch["fields"] or "end_ts" in ch["fields"]:
            out["retimed"].append(eid)
        if "start_ts" in ch["fields"] or "title" in ch["fields"]:
            out["renamed"].append(eid)

        # 2. the repeat schedule
        cp_ser = db.series(db.event(copy_id)["series_id"])
        if ch["series_new"] and cp_ser:
            cols = [c for c in SERIES_COPY if c not in ("last_event_id", "setup")]
            sid = db.c.execute(f"INSERT INTO series ({', '.join(cols)}, last_event_id) VALUES "
                               f"({', '.join('?' for _ in cols)}, ?)", (*(cp_ser[c] for c in cols), eid)).lastrowid
            db.c.execute("UPDATE events SET series_id=? WHERE id=?", (sid, eid))
            real_ser = db.series(sid)
        elif real_ser and ch["series_removed"]:
            db.c.execute("UPDATE events SET series_id=NULL WHERE id=?", (eid,))
            db.c.execute("DELETE FROM series WHERE id=? AND active=0", (real_ser["id"],))
            real_ser = None
        elif real_ser and ch["series"] and scope != "this":
            sf = dict(ch["series"])
            if not in_series:
                sf["last_event_id"] = eid  # restarted: repeats continue from this event
            db.c.execute(f"UPDATE series SET {', '.join(k + '=?' for k in sf)} WHERE id=?", (*sf.values(), real_ser["id"]))
            real_ser = db.series(real_ser["id"])

        # 3. other occurrences that already exist
        if in_series and scope in ("future", "all"):
            shared = {k: v for k, v in ch["fields"].items() if k in SHARED_FIELDS}
            new = db.event(eid)
            clock_changed = ("start_ts" in ch["fields"] or "end_ts" in ch["fields"] or "no_end" in ch["fields"])
            others = db.all("SELECT * FROM events WHERE series_id=? AND id!=? AND status IN ('open','scheduled') "
                            "AND end_ts > ? ORDER BY start_ts", real_ser["id"], eid, now)
            for o in others:
                if scope == "future" and o["start_ts"] <= b["start_ts"]:
                    continue
                f = dict(shared)
                if clock_changed:
                    start = with_clock(o["start_ts"], new["start_ts"], tz)
                    f.update(start_ts=start, end_ts=start + (new["end_ts"] - new["start_ts"]), no_end=new["no_end"])
                    if o["status"] == "scheduled" and real_ser["post_ahead_min"]:
                        f["post_at"] = start - real_ser["post_ahead_min"] * 60
                    f = {k: v for k, v in f.items() if o[k] != v}
                f = event_updates(o, f)
                if f:
                    db.c.execute(f"UPDATE events SET {', '.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), o["id"]))
                _apply_slots(o["id"], ch, _slot_mapping(base["slots"], db.slots(o["id"])))
                out["events"].append(o["id"])
                if "channel_id" in shared and o["message_id"]:
                    out["moved"][o["id"]] = o["channel_id"]
                if "start_ts" in f:
                    out["retimed"].append(o["id"])
                if "start_ts" in f or "title" in f:
                    out["renamed"].append(o["id"])

        # 4. what new repeats are made from, and when the next one is
        if real_ser and real_ser["active"]:
            upd = {}
            if scope == "this" and in_series:
                if not real_ser["setup"] and has_changes(ch):  # keep future repeats on the old setup
                    upd["setup"] = json.dumps(series_setup(b, base["slots"]))
            else:
                upd["setup"] = json.dumps(series_setup(db.event(eid), db.slots(eid)))
            if scope != "this":
                latest = db.event(real_ser["last_event_id"]) or db.event(eid)
                if latest["status"] in ("tpl", "edit", "draft"):
                    latest = db.event(eid)
                days = json.loads(real_ser["days"])
                anchor = real_ser["anchor_dom"]
                if latest["id"] == eid and "start_ts" in ch["fields"]:
                    anchor = datetime.fromtimestamp(latest["start_ts"], tz).day
                    upd["anchor_dom"] = anchor
                if ch["series"] or ch["series_new"] or "start_ts" in ch["fields"] or "end_ts" in ch["fields"]:
                    upd["next_start_ts"] = next_occurrence(latest["start_ts"], real_ser["repeat"], days, anchor, tz)
            if upd:
                db.c.execute(f"UPDATE series SET {', '.join(k + '=?' for k in upd)} WHERE id=?",
                             (*upd.values(), real_ser["id"]))
    discard_edit(copy_id)
    return out


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
