"""Parsing and formatting: times, durations, days, emoji and role lists."""
from __future__ import annotations

from .database import *  # noqa: F401,F403

# =========================================================================== #
# Parsing: times, durations, days, emoji
# =========================================================================== #
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
CLOCK_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", re.I)
DATE_RE = re.compile(
    r"^(?:(today|tomorrow|tmrw?)"
    r"|(\d{4})-(\d{1,2})-(\d{1,2})"
    r"|(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?"
    r"|(mon|tue|wed|thu|fri|sat|sun)[a-z]*)\s+(.+)$",
    re.I,
)
DUR_RE = re.compile(r"^(?:(\d+(?:\.\d+)?)\s*h(?:ours?|rs?)?)?\s*(?:(\d+)\s*m(?:ins?|inutes?)?)?$", re.I)
ROLE_MENTION_RE = re.compile(r"<@&(\d+)>")
CUSTOM_EMOJI_RE = re.compile(r"^<a?:\w+:\d+>$")
TIME_HELP = "Try `sat 9pm`, `tomorrow 20:30`, `11/28 9pm` or `2026-11-28 21:00`."


def parse_clock(s: str) -> tuple[int, int]:
    m = CLOCK_RE.match(s.strip())
    if not m:
        raise UserError(f"Couldn't read the time `{s}`. {TIME_HELP}")
    h, mi, ap = int(m[1]), int(m[2] or 0), (m[3] or "").lower()
    if ap:
        if not 1 <= h <= 12:
            raise UserError(f"`{s}` isn't a valid 12-hour time.")
        h = h % 12 + (12 if ap == "pm" else 0)
    if not (0 <= h < 24 and 0 <= mi < 60):
        raise UserError(f"`{s}` isn't a valid time.")
    return h, mi


def parse_time(text: str, tz: ZoneInfo) -> int:
    t = text.strip()
    if re.fullmatch(r"\d{9,11}", t):
        return int(t)
    if m := re.fullmatch(r"<t:(\d+)(?::\w)?>", t):
        return int(m[1])
    now = datetime.now(tz)
    m = DATE_RE.match(t)
    try:
        if m:
            rel, y, mo, d, us_m, us_d, us_y, wd, clock = m.groups()
            if rel:
                day = now.date() + timedelta(days=0 if rel.lower() == "today" else 1)
            elif y:
                day = date(int(y), int(mo), int(d))
            elif us_m:
                yr = int(us_y) if us_y else now.year
                if us_y and yr < 100:
                    yr += 2000
                day = date(yr, int(us_m), int(us_d))
                if not us_y and day < now.date():
                    day = day.replace(year=yr + 1)
            else:
                day = now.date() + timedelta(days=(WEEKDAYS.index(wd.lower()[:3]) - now.weekday()) % 7)
            h, mi = parse_clock(clock)
            dt = datetime(day.year, day.month, day.day, h, mi, tzinfo=tz)
            if wd and dt <= now:
                dt += timedelta(days=7)
        else:
            h, mi = parse_clock(t)
            dt = now.replace(hour=h, minute=mi, second=0, microsecond=0)
            if dt <= now:
                dt += timedelta(days=1)
    except ValueError:
        raise UserError(f"Couldn't read the date `{text}`. {TIME_HELP}")
    return int(dt.timestamp())


def parse_end(text: Optional[str], start: int, tz: ZoneInfo) -> int:
    if not text or not text.strip():
        return start + 2 * 3600
    t = text.strip()
    m = DUR_RE.match(t)
    if m and (m[1] or m[2]):
        end = start + int(float(m[1] or 0) * 3600) + int(m[2] or 0) * 60
    elif CLOCK_RE.match(t):
        h, mi = parse_clock(t)
        base = datetime.fromtimestamp(start, tz).replace(hour=h, minute=mi, second=0)
        if base.timestamp() <= start:
            base += timedelta(days=1)
        end = int(base.timestamp())
    else:
        end = parse_time(t, tz)
    if end <= start:
        raise UserError("The end must be after the start.")
    return end


DAY_FULL = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def parse_hhmm(text: str, what: str) -> tuple[int, int]:
    """'20:00', '2000', '20.00', '20-00', '20h00', '8pm', '8:30 pm' -> (20, 0)."""
    t = (text or "").strip().lower().replace(" ", "")
    t = re.sub(r"^(\d{1,2})[.\-h](\d{2})", r"\1:\2", t)
    if re.fullmatch(r"\d{3,4}", t):
        t = f"{t[:-2]}:{t[-2:]}"
    try:
        return parse_clock(t)
    except UserError:
        raise UserError(f"{what} `{text}` isn't a time. Use HH:MM, for example `20:00`.")


def parse_date(text: str, tz: ZoneInfo) -> Optional[date]:
    """'' -> None; 'today', 'tomorrow', 'sat', '2026-12-05', '5 Dec', 'Dec 5', '25/12' -> date."""
    t = (text or "").strip().lower().rstrip(".")
    if not t:
        return None
    today = datetime.now(tz).date()
    if t in ("today", "tdy"):
        return today
    if t in ("tomorrow", "tmr", "tmrw"):
        return today + timedelta(days=1)
    if t[:3] in WEEKDAYS and re.fullmatch(r"[a-z]+", t):
        return today + timedelta(days=(WEEKDAYS.index(t[:3]) - today.weekday()) % 7)
    y = m = d = None
    try:
        if mm := re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", t):
            y, m, d = int(mm[1]), int(mm[2]), int(mm[3])
        elif mm := re.fullmatch(r"(\d{1,2})\s*([a-z]{3})[a-z]*,?\s*(\d{4})?", t):
            d, m, y = int(mm[1]), MONTHS.index(mm[2]) + 1, mm[3] and int(mm[3])
        elif mm := re.fullmatch(r"([a-z]{3})[a-z]*\s*(\d{1,2}),?\s*(\d{4})?", t):
            m, d, y = MONTHS.index(mm[1]) + 1, int(mm[2]), mm[3] and int(mm[3])
        elif mm := re.fullmatch(r"(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?", t):
            a, b = int(mm[1]), int(mm[2])
            if a <= 12 and b <= 12 and a != b:
                raise UserError(f"`{text}` could be day/month or month/day. Write it like `5 Dec` or `2026-12-05`.")
            d, m = (a, b) if a > 12 or a == b else (b, a)
            y = mm[3] and (int(mm[3]) + (2000 if int(mm[3]) < 100 else 0))
        else:
            raise ValueError
        result = date(y or today.year, m, d)
        if not y and result < today:
            result = result.replace(year=today.year + 1)
        return result
    except (ValueError, IndexError):
        raise UserError(f"Couldn't read the date `{text}`. Try `2026-12-05`, `5 Dec`, `sat` or `tomorrow`.")


def event_times(values: dict, tz: ZoneInfo, days: list[int] = (), *, editing=False) -> tuple[int, int]:
    """Date + HH:MM start/end (+ optional weekdays) -> (start_ts, end_ts).

    Creating: with days ticked, the first event is the next ticked day (on/after the date) that hasn't
    passed; without days, the date (blank = today, or tomorrow if the time has passed).
    """
    h, mi = parse_hhmm(values["start"], "Start time")
    now = datetime.now(tz)
    d0 = parse_date(values.get("date", ""), tz)
    base = d0 or now.date()
    start = None
    for i in range(0 if editing else 15):
        d = base + timedelta(days=i)
        if days and d.weekday() not in days:
            continue
        ts = int(datetime(d.year, d.month, d.day, h, mi, tzinfo=tz).timestamp())
        if ts > now.timestamp() or (d0 and not days):
            start = ts
            break
    if editing:
        start = int(datetime(base.year, base.month, base.day, h, mi, tzinfo=tz).timestamp())
    if start is None:
        raise UserError("Couldn't find a date for that. Check the date and the ticked days.")
    if values.get("end"):
        eh, em = parse_hhmm(values["end"], "End time")
        sd = datetime.fromtimestamp(start, tz)
        end_dt = datetime(sd.year, sd.month, sd.day, eh, em, tzinfo=tz)
        if end_dt.timestamp() <= start:
            end_dt += timedelta(days=1)  # ends after midnight
        end = int(end_dt.timestamp())
    else:
        end = start + 2 * 3600
    if not editing and end <= now.timestamp():
        raise UserError("That time has already passed. Pick a later date or time.")
    return start, end


def check_emoji(e: Optional[str], guild=None) -> Optional[str]:
    if not e or not e.strip():
        return None
    e = e.strip()
    if CUSTOM_EMOJI_RE.fullmatch(e):
        return e
    if re.fullmatch(r":[A-Za-z0-9_+\-]+:", e):
        # Discord shortcuts use aliases as well as Unicode's descriptive names.
        code = e.lower()
        if code == ":triangular_flag_on_post:":
            return "🚩"
        converted = emoji_lib.emojize(code, language="alias", variant="emoji_type")
        if emoji_lib.is_emoji(converted):
            return converted
        matches = [em for em in getattr(guild, "emojis", ()) if em.name.lower() == e[1:-1].lower()]
        if len(matches) == 1:
            return str(matches[0])
        if len(matches) > 1:
            raise UserError("More than one server emoji has that name. Paste its full <:name:id> code.")
        raise UserError(f"Unknown emoji shortcut `{e}`. Paste the emoji itself, or a server emoji's <:name:id> code.")
    if emoji_lib.is_emoji(e):
        return e
    raise UserError("Use one emoji, such as 🚩 or :triangular_flag_on_post:, or a server emoji like <:name:123>.")


def fmt_local(ts: int, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d %H:%M")


def fmt_duration(sec: int) -> str:
    h, m = divmod(sec // 60, 60)
    return f"{h}h{m}m" if h and m else (f"{h}h" if h else f"{m}m")


def fmt_minutes(mins: int) -> str:
    if mins % 1440 == 0:
        return f"{mins // 1440} day" + ("s" if mins // 1440 > 1 else "")
    if mins % 60 == 0:
        return f"{mins // 60}h"
    return f"{mins} min"


def role_mentions(ids) -> str:
    return " ".join(f"<@&{r}>" for r in ids)


def load_limits(slot) -> dict[int, int]:
    return {int(k): int(v) for k, v in json.loads(slot["role_limits"] or "{}").items()}


def member_role_ids(m) -> set[int]:
    return {r.id for r in getattr(m, "roles", [])}


def resolve_roles(entries, guild: discord.Guild, warnings: list[str]) -> list[int]:
    """Template roles may be IDs or names (names keep templates.json portable)."""
    out = []
    for r in entries or []:
        if isinstance(r, int) or str(r).isdigit():
            out.append(int(r))
            continue
        role = discord.utils.find(lambda x: x.name.lower() == str(r).lower(), guild.roles)
        if role:
            out.append(role.id)
        else:
            warnings.append(f"Role `{r}` from the template doesn't exist on this server, so it was skipped.")
    return out


def resolve_limits(limits, guild, warnings) -> dict[int, int]:
    out = {}
    for key, val in (limits or {}).items():
        ids = resolve_roles([key], guild, warnings)
        if ids:
            out[ids[0]] = int(val)
    return out


def ping_parts(ping: Optional[str]) -> tuple[list[int], Optional[str]]:
    ping = ping or ""
    roles = [int(x) for x in ROLE_MENTION_RE.findall(ping)]
    everyone = "@everyone" if "@everyone" in ping else ("@here" if "@here" in ping else None)
    return roles, everyone


def build_ping(roles: list[int], everyone: Optional[str]) -> Optional[str]:
    parts = ([everyone] if everyone else []) + [f"<@&{r}>" for r in roles]
    return " ".join(parts) or None




BEFORE_RE = re.compile(r"^(?:(\d+)\s*d(?:ays?)?)?\s*(?:(\d+)\s*h(?:ours?|rs?)?)?\s*(?:(\d+)\s*m(?:ins?|inutes?)?)?\s*(?:before)?$", re.I)


def fmt_hm(mins: int) -> str:
    """1515 -> '1d1h15m'."""
    d, rest = divmod(mins, 1440)
    h, m = divmod(rest, 60)
    return "".join([f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m" if m else ""]) or "0m"


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
