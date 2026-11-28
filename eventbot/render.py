"""Drawing the public event post."""
from __future__ import annotations

from .ui import *  # noqa: F401,F403

# =========================================================================== #
# Rendering the public post
# =========================================================================== #
def chunk_lines(lines: list[str], limit=1024) -> list[str]:
    chunks, cur = [], ""
    for ln in lines:
        add = ln if not cur else "\n" + ln
        if len(cur) + len(add) > limit:
            chunks.append(cur)
            cur = ln[:limit]
        else:
            cur += add
    if cur:
        chunks.append(cur)
    return chunks or ["​"]


TIME_LINE_RE = re.compile(r"^\s*(time|when|date)\s*:?\s*$", re.I)


def has_time_line(ev) -> bool:
    return any(TIME_LINE_RE.match(l) for l in (ev["info"] or "").splitlines())


def event_time_text(ev) -> str:
    s, e = ev["start_ts"], ev["end_ts"]
    if ev["needs_time"]:
        return "not set yet"
    span = f"<t:{s}:F>" if ev["no_end"] else f"<t:{s}:F> - <t:{e}:{'t' if e - s < 86400 else 'F'}>"
    return f"{span} (<t:{s}:R>)"


def info_lines(info: Optional[str], ev=None) -> list[str]:
    """'Server: EU-1' -> 'Server : **EU-1**'. A bare 'Time:' line is filled with the event time.
    Lines without a colon are kept as written."""
    out = []
    for line in (info or "").splitlines():
        if not line.strip():
            continue
        if ev is not None and (m := TIME_LINE_RE.match(line)):
            out.append(f"{m[1].strip().title()} : **{event_time_text(ev)}**")
            continue
        label, sep, value = line.partition(":")
        if sep and label.strip() and value.strip() and len(label) <= 30 and "**" not in value:
            out.append(f"{label.strip()} : **{value.strip()}**")
        else:
            out.append(line.strip())
    return out


def post_description(ev) -> str:
    parts = []
    if lines := info_lines(ev["info"], ev):
        parts.append("\n".join(lines))
    if ev["description"]:
        parts.append(ev["description"])
    return "\n\n".join(parts)[:4000]


def render_embed(event_id: int, compact=False) -> discord.Embed:
    ev = db.event(event_id)
    slots = db.slots(event_id)
    signups = db.signups(event_id)
    conf: dict[int, list] = {}
    wait: dict[int, list] = {}
    for s in signups:
        (wait if s["waitlisted"] else conf).setdefault(s["slot_id"], []).append(s)

    status = ev["status"]
    title = ev["title"] if status != "cancelled" else f"✖️ {ev['title']} (Cancelled)"
    color = {"closed": 0x4E5058, "cancelled": 0x95A5A6}.get(status, ev["color"] or EMBED_COLOR)
    embed = discord.Embed(title=title[:256], description=post_description(ev) or None, color=color)
    if ev["image_url"]:
        embed.set_image(url=ev["image_url"])
    s, e = ev["start_ts"], ev["end_ts"]
    if has_time_line(ev):
        pass  # the time is shown in the info lines instead
    elif ev["needs_time"]:
        embed.add_field(name="Time", value="⚠️ Not set yet. Press **🕒 Time** in the panel.", inline=False)
    else:
        span = f"<t:{s}:F>" if ev["no_end"] else f"<t:{s}:F> - <t:{e}:{'t' if e - s < 86400 else 'F'}>"
        embed.add_field(name="Time", value=f"{span}\n🕒 <t:{s}:R>", inline=False)
    open_to = json.loads(ev["allowed_roles"])
    if open_to and not ev["no_signup"]:
        embed.add_field(name="Open to", value="🔒 " + role_mentions(open_to), inline=False)
    if ev["no_signup"]:
        slots = []  # announcement: no slot columns

    for slot in slots:
        names = conf.get(slot["id"], [])
        waits = wait.get(slot["id"], [])
        head = f"{slot['emoji'] + ' ' if slot['emoji'] else ''}{slot['name']} ({len(names)}/{slot['max'] or '∞'})"
        lines = []
        req = json.loads(slot["roles"])
        if req:
            lines.append("🔒 " + role_mentions(req))
        limits = load_limits(slot)
        if limits:
            used = lambda r: sum(r in json.loads(n["roles"]) for n in names)  # noqa: E731
            lines.append(" • ".join(f"<@&{r}> {used(r)}/{m}" for r, m in limits.items()))
        shown = names[:8] if compact else names
        lines += ["> " + discord.utils.escape_markdown(" ".join(n["display_name"].splitlines())) for n in shown]
        if compact and len(names) > 8:
            lines.append(f"> *…and {len(names) - 8} more*")
        for i, chunk in enumerate(chunk_lines(lines or ["-"])):
            if len(embed.fields) >= 24:  # keep one field free for the Waitlist column
                break
            embed.add_field(name=head[:256] if i == 0 else "\u200b", value=chunk, inline=True)

    # Show each person's requested slot icon. Each slot has its own promotion queue.
    if ev["waitlist"] and not ev["no_signup"]:
        slot_icons = {sl["id"]: sl["emoji"] or "⏳" for sl in slots}
        waiting = sorted((w for ws in wait.values() for w in ws), key=lambda w: (w["waitlist_seq"], w["joined_at"]))
        if compact and len(waiting) > 8:
            wl = [f"{len(waiting)} waiting"]
        else:
            wl = [f"> {slot_icons.get(w['slot_id'], '⏳')} " +
                  discord.utils.escape_markdown(" ".join(w["display_name"].splitlines())) for w in waiting]
        for i, chunk in enumerate(chunk_lines(wl or ["-"])):
            if len(embed.fields) >= 25:
                break
            title = (f"Waitlist ({len(waiting)})" if waiting else "Waitlist") if i == 0 else "\u200b"
            embed.add_field(name=title, value=chunk, inline=True)

    parts = []
    creator = ev["creator_name"]
    if not creator and ev["creator_id"]:  # events made before names were saved
        u = bot.get_user(ev["creator_id"])
        creator = u and (u.global_name or u.name)
    if creator:
        parts.append(f"Created by {creator}")
    ser = db.series(ev["series_id"])
    if ser and (ser["active"] or status == "draft"):
        parts.append(repeat_sentence(ser))
    footer = " • ".join(parts) or "\u200b"
    prefix = {"draft": "DRAFT (not posted) • ", "scheduled": "SCHEDULED • ", "closed": "Signups closed • "}.get(status, "")
    embed.set_footer(text=prefix + footer)
    if not compact and len(embed) > 6000:
        return render_embed(event_id, compact=True)
    return embed


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
