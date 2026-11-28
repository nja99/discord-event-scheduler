"""Repeating events: next dates, the repeat schedule, post and cleanup rules."""
from __future__ import annotations

from .parsing import *  # noqa: F401,F403

# =========================================================================== #
# Recurrence
# =========================================================================== #
REPEAT_LABEL = {"once": "One time", "daily": "Daily", "weekly": "Weekly", "biweekly": "Every 2 weeks", "monthly": "Monthly"}


def next_occurrence(ts: int, repeat: str, days: list[int], anchor_dom: Optional[int], tz: ZoneInfo) -> int:
    """Next start after ts, same local wall-clock time (DST-safe)."""
    d = datetime.fromtimestamp(ts, tz)
    day = d.date()
    if repeat == "daily":
        nd = day + timedelta(days=1)
    elif repeat == "weekly":
        nd = next((day + timedelta(days=i) for i in range(1, 8) if (day + timedelta(days=i)).weekday() in days),
                  day + timedelta(days=7)) if days else day + timedelta(days=7)
    elif repeat == "biweekly":
        nd = day + timedelta(days=14)
    elif repeat == "monthly":
        y, m = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
        nd = date(y, m, min(anchor_dom or day.day, calendar.monthrange(y, m)[1]))
    else:
        raise ValueError(repeat)
    return int(datetime(nd.year, nd.month, nd.day, d.hour, d.minute, tzinfo=tz).timestamp())


def describe_series(s) -> str:
    txt = REPEAT_LABEL.get(s["repeat"], s["repeat"])
    days = json.loads(s["days"])
    if days and s["repeat"] == "weekly":
        txt += " on " + ", ".join(DAY_NAMES[d] for d in days)
    return txt


def repeat_sentence(ser) -> str:
    """'Repeats weekly on Saturday and Sunday', 'Repeats daily', 'Repeats every 2 weeks'…"""
    days = json.loads(ser["days"])
    if ser["repeat"] == "weekly" and days:
        names = [DAY_FULL[d] for d in sorted(days)]
        if len(names) == 7:
            return "Repeats daily"
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return f"Repeats weekly on {joined}"
    return {"daily": "Repeats daily", "weekly": "Repeats weekly", "biweekly": "Repeats every 2 weeks",
            "monthly": "Repeats monthly"}.get(ser["repeat"], "Repeats")


def active_series(ev):
    ser = db.series(ev["series_id"])
    return ser if ser and ser["active"] else None


def set_repeat(ev, tz: ZoneInfo, *, repeat=None, days=None, post_ahead=..., post_after=..., until=...):
    """Create/update/stop the recurring schedule attached to an event."""
    ser = db.series(ev["series_id"])
    is_draft = ev["status"] == "draft"
    if repeat == "once":
        if ser:
            if is_draft:
                db.run("DELETE FROM series WHERE id=?", ser["id"])
                db.update_event(ev["id"], series_id=None)
            else:
                db.update_series(ser["id"], active=0)
        return
    if ser is None:
        if repeat is None:
            raise UserError("Pick how often it repeats first.")
        sid = db.run(
            "INSERT INTO series (guild_id, repeat, days, anchor_dom, next_start_ts, last_event_id, active, shadow) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ev["guild_id"], repeat, "[]", datetime.fromtimestamp(ev["start_ts"], tz).day,
            next_occurrence(ev["start_ts"], repeat, [], None, tz), ev["id"], 0 if is_draft else 1,
            1 if is_staged(ev) else 0,  # a panel's unsaved copy: nothing runs it until Save
        )
        db.update_event(ev["id"], series_id=sid)
        ser = db.series(sid)
    f = {}
    if repeat is not None:
        f["repeat"] = repeat
    if days is not None:
        f["days"] = json.dumps(sorted(days))
    if post_ahead is not ...:
        f["post_ahead_min"] = post_ahead
    if post_after is not ...:
        f["post_after_min"] = post_after
    if until is not ...:
        f["until_ts"] = until
    if not is_draft:
        f["active"] = 1
    if "repeat" in f or "days" in f or not ser["active"]:
        latest = db.event(ser["last_event_id"]) or ev
        f["next_start_ts"] = next_occurrence(latest["start_ts"], f.get("repeat", ser["repeat"]),
                                             json.loads(f.get("days", ser["days"])), ser["anchor_dom"], tz)
    db.update_series(ser["id"], **f)




def is_staged(ev) -> bool:
    return isinstance(ev, dict) and bool(ev.get("_staged"))


def current_repeat(ev) -> tuple[str, list[int]]:
    """('once'|'weekly'|'biweekly'|'monthly', days) with daily/same-weekday normalised to weekly days."""
    ser = db.series(ev["series_id"])
    if not ser or not (ser["active"] or ev["status"] == "draft"):
        return "once", []
    days = json.loads(ser["days"])
    if ser["repeat"] == "daily":
        return "weekly", list(range(7))
    if ser["repeat"] == "weekly":
        return "weekly", sorted(days) or [datetime.fromtimestamp(ev["start_ts"], db.tz(ev["guild_id"])).weekday()]
    return ser["repeat"], days


def parse_cleanup_delay(text: str) -> Optional[int]:
    value = text.strip().lower()
    if value in ("", "off", "none", "never"):
        return None
    if value in ("0", "0m", "0h", "0d", "at end"):
        return 0
    match = BEFORE_RE.fullmatch(value)
    if not match or not any(match.groups()) or value.endswith("before"):
        raise UserError("Use off, 0m (no delay), or a delay such as 30m, 2h or 1d.")
    return int(match[1] or 0) * 1440 + int(match[2] or 0) * 60 + int(match[3] or 0)


def cleanup_deadline(ev, settings=None) -> Optional[int]:
    settings = settings if settings is not None else db.cleanup_settings(ev["guild_id"])
    if not settings["auto_delete_enabled"] or ev["needs_time"]:
        return None
    key = "no_end_delete_after_min" if ev["no_end"] else "delete_after_min"
    delay = settings[key]
    if delay is None:
        return None
    return (ev["start_ts"] if ev["no_end"] else ev["end_ts"]) + delay * 60


def cleanup_label(settings) -> str:
    end = settings["delete_after_min"]
    start = settings["no_end_delete_after_min"]
    end_text = "Off" if end is None else "At end" if end == 0 else f"{fmt_hm(end)} after end"
    start_text = "Off" if start is None else "At start" if start == 0 else f"{fmt_hm(start)} after start"
    enabled = "On" if settings["auto_delete_enabled"] else "Off"
    return f"**Auto-delete:** {enabled} (server-wide)\nWith end: {end_text} · No end: {start_text}"


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
