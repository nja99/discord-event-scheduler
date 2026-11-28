"""Manager panel building blocks: choices, form fields, post-time rules, new drafts."""
from __future__ import annotations

from .actions import *  # noqa: F401,F403


# =========================================================================== #
# Manage panel (used for drafts AND live events)
# =========================================================================== #
COLORS = [  # (value, name, emoji)
    (0xF1C40F, "Yellow (default)", "🟡"), (0xE74C3C, "Red", "🔴"), (0xE67E22, "Orange", "🟠"),
    (0x2ECC71, "Green", "🟢"), (0x3498DB, "Blue", "🔵"), (0x9B59B6, "Purple", "🟣"),
    (0xE91E63, "Pink", "🌸"), (0x1ABC9C, "Teal", "🐳"), (0x95A5A6, "Grey", "⚪"), (0x2B2D31, "Dark", "⚫"),
]


def color_label(value) -> str:
    for v, n, e in COLORS:
        if v == (value or 0xF1C40F):
            return f"{e} {n}"
    return f"#{value:06X}"


REMIND_TARGETS = [
    ("signups", "Everyone signed up", "Pings each person with a spot, in the event's thread", "👥"),
    ("everyone", "@everyone", "Pings the whole server, in the channel", "📢"),
    ("here", "@here", "Pings everyone online, in the channel", "📣"),
    ("roles", "The event's ping roles", "The roles set under Audience, in the channel", "🏷️"),
]
REMINDER_CHOICES = [0, 5, 10, 15, 30, 45, 60, 120, 180, 360, 720, 1440]
STATUS_TEXT = {"draft": "📝 Draft (not posted yet)", "scheduled": "🗓️ Scheduled to post", "open": "🟢 Live, signups open",
               "closed": "⚫ Ended, signups closed", "cancelled": "✖️ Cancelled"}
PAGE_HINT = {
    "more": "Edit the series, cancel, delete, repost, save as a template, or clone.",
    "main": "Press Edit next to anything. Nothing changes until you press Save.",
    "series": "How often it repeats, its days and times, when it stops, and single dates to cancel. "
              "Save asks which events to apply it to.",
    "slots": "Pick a slot to edit who can join it and per-role caps, or add one.",
    "slot": "Edit this slot. Role caps limit how many of a role fit (e.g. max 5 Officers).",
    "schedule": "When the reminder goes out and who it pings. It's posted in a thread under the event.",
    "audience": "Pick the roles to ping in the menu. Green = on, red = off. Sign up off = announcement.",
    "members": "Only this occurrence. Other repeats have separate attendees. Manual adds skip locks and caps.",
    "look": "Give everyone with a spot a role, and pick the post's color.",
    "time": "Pick repeat days, type the times, then submit.",
    "confirm": "Please confirm.",
}


def name_fields(ev=None) -> list[dict]:
    f = [dict(key="title", label="Event name", required=True, max=200, placeholder="Weekly Raid",
              default=ev["title"] if ev else None)]
    if ev:
        f.append(dict(key="info", label="Info lines (optional)", long=True, max=800, default=ev["info"],
                      placeholder="Server: EU-1\nTime:\nMeet at: Main hall",
                      hint="One per line as Label: value. A line with just Time: shows the event time there"))
        f.append(dict(key="description", label="Description / note (optional)", long=True, max=1000,
                      default=ev["description"], placeholder="Anything people should know or bring"))
    return f




POST_REL_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(m|mins?|minutes?|h|hrs?|hours?|d|days?|w|weeks?)\s*(before|after)?$", re.I)


def fmt_before(mins: int, word: str = "before") -> str:
    if mins % 1440 == 0:
        return f"{mins // 1440}d {word}"
    if mins % 60 == 0:
        return f"{mins // 60}h {word}"
    return f"{mins}m {word}"


def describe_post_rule(before, after) -> str:
    if before:
        return f"{fmt_hm(before)} before each one starts"
    if after:
        return f"{fmt_before(after, 'after')} the previous one ends"
    return "when the previous one ends"


DEFAULT_REPEAT_POST_MIN = 24 * 60  # repeats are posted 24h before their own start unless set


def parse_post(text: str, start: int, tz: ZoneInfo) -> tuple[Optional[int], Optional[int], None]:
    """How long before the event the signup is posted: '24h', '2h', '30m', '1h30m', '2d'.
    Returns (post_at for this event, minutes_before, None). Blank -> (None, None, None)."""
    t = (text or "").strip().lower()
    if not t or t in ("now", "none", "-", "0"):
        return None, None, None
    m = BEFORE_RE.match(t)
    if not m or not any(m.groups()):
        if re.fullmatch(r"\d+", t):
            raise UserError(f"Add h or m to `{text}`: for example `{t}h` (hours) or `{t}m` (minutes).")
        raise UserError(f"Couldn't read `{text}`. Type how long before the event, like `24h`, `2h`, `30m` or `1h30m`.")
    mins = int(m[1] or 0) * 1440 + int(m[2] or 0) * 60 + int(m[3] or 0)
    if mins <= 0:
        raise UserError("Use a time above 0, like `24h` or `30m`.")
    return start - mins * 60, mins, None










def post_default(ev, tz) -> Optional[str]:
    ser = db.series(ev["series_id"])
    on = ser and (ser["active"] or ev["status"] == "draft")
    ahead = ser["post_ahead_min"] if on else None
    if ahead:
        return fmt_hm(ahead)
    if ev["status"] in ("draft", "scheduled") and ev["post_at"] and not ev["needs_time"]:
        return fmt_hm((ev["start_ts"] - ev["post_at"]) // 60)
    return None




def time_fields(ev, tz) -> list[dict]:
    blank = bool(ev["needs_time"])
    sd = datetime.fromtimestamp(ev["start_ts"], tz)
    ed = datetime.fromtimestamp(ev["end_ts"], tz)
    rep, days = current_repeat(ev)
    hint = "Tick nothing for a one-time event. All seven = daily"
    if rep in ("biweekly", "monthly"):
        hint = f"Now repeats {REPEAT_LABEL[rep].lower()}. Tick days to switch to weekly"
    return [
        dict(key="date", label="Date (optional)", max=20, placeholder="2026-12-15  /  15 Dec  /  sat",
             default=None if blank else sd.strftime("%Y-%m-%d"),
             hint="The day it happens. Repeating: the first date. Blank = the next ticked day, or today/tomorrow"),
        dict(key="days", label="Repeat every week on", kind="days", default=days if rep == "weekly" else [], hint=hint),
        dict(key="start", label="Start time (24h clock)", required=True, max=5, placeholder="20:00",
             default=None if blank else sd.strftime("%H:%M"), hint="HH:MM, e.g. 20:00 or 09:30. Server timezone"),
        dict(key="end", label="End time (24h clock, optional)", max=5, placeholder="22:00",
             default=None if blank or ev["no_end"] else ed.strftime("%H:%M"), hint="HH:MM. Leave empty for no end time"),
        dict(key="post", label="Post the signup … before the event", max=12, default=post_default(ev, tz),
             placeholder="1D1H15M  /  24H  /  2H30M  /  30M",
             hint="Hours/minutes before each event starts. Empty = when published (repeats: 24h)"),
    ]


def create_draft(guild: discord.Guild, channel_id: int, user_id: int, details: dict, template) -> tuple[int, list[str]]:
    tpl = template if isinstance(template, dict) else all_templates(guild.id).get(template)
    if tpl is None:
        raise UserError(f"Template `{template}` not found.")
    if details["end_ts"] <= time.time():
        raise UserError("That event would already be over.")
    warnings: list[str] = []
    eid = db.run(
        """INSERT INTO events (guild_id, channel_id, creator_id, title, description, start_ts, end_ts, post_at, ping,
           allowed_roles, reminder_min, waitlist, status, created_at, needs_time, creator_name, remind_target,
           color, image_url, attendee_role, info)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?)""",
        guild.id, channel_id, user_id, details["title"], details.get("description") or tpl.get("description"),
        details["start_ts"], details["end_ts"], details.get("post_at"), tpl.get("ping"),
        json.dumps(resolve_roles(tpl.get("open_to"), guild, warnings)), tpl.get("reminder", 15),
        int(tpl.get("waitlist", True)), int(time.time()), int(details.get("needs_time", 0)),
        details.get("creator_name"), tpl.get("remind_target", "signups"),
        tpl.get("color"), tpl.get("image_url"),
        (resolve_roles([tpl["attendee_role"]], guild, warnings) or [None])[0] if tpl.get("attendee_role") else None,
        tpl.get("info"),
    )
    apply_template_slots(eid, tpl, guild, warnings)
    if tpl.get("ping_roles"):
        ids = resolve_roles(tpl["ping_roles"], guild, warnings)
        if ids:
            db.update_event(eid, ping=build_ping(ids, tpl.get("ping_everyone")))
    if tpl.get("announcement"):
        db.update_event(eid, no_signup=1)
    return eid, warnings


def apply_template_slots(eid, tpl, guild, warnings):
    db.run("DELETE FROM slots WHERE event_id=?", eid)
    for s in tpl.get("slots", [])[:MAX_SLOTS]:
        db.add_slot(eid, s["name"][:80], s.get("emoji"), int(s.get("max", 0)),
                    resolve_roles(s.get("roles"), guild, warnings), resolve_limits(s.get("role_limits"), guild, warnings))


PAGE_TITLE = {"series": "🔁 Edit Series", "time": "🕒 Time", "look": "🎨 Attendee role & color", "slots": "🧩 Signup options", "slot": "🧩 Edit slot", "schedule": "⏰ Reminders",
              "audience": "📣 Channel, mentions & who can sign up", "members": "👥 Members", "more": "⚙️ More",
              "confirm": "⚠️ Please confirm"}


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
