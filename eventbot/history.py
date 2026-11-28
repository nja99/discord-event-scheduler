"""Server event history and signup exports."""
from __future__ import annotations

from .panel import *  # noqa: F401,F403

# =========================================================================== #
# Audit history
# =========================================================================== #
AUDIT_LABELS = {
    "title": "Name", "description": "Description", "info": "Info lines", "start_ts": "Starts", "end_ts": "Ends",
    "post_at": "Post time", "status": "Status", "channel_id": "Channel", "message_id": "Post ID",
    "series_id": "Series ID", "thread_id": "Thread ID", "discord_event_id": "Discord calendar event ID",
    "ping": "Mentions", "allowed_roles": "Allowed roles", "reminder_min": "Reminder (minutes)",
    "remind_target": "Reminder audience", "native": "Discord calendar", "waitlist": "Waitlist",
    "no_end": "No end time", "needs_time": "Time needs setting", "no_signup": "Announcement only", "color": "Color",
    "image_url": "Image", "attendee_role": "Attendee role", "delete_after_min": "Auto-delete delay (minutes)",
    "name": "Slot name", "emoji": "Emoji", "max": "Capacity", "position": "Position", "roles": "Role locks",
    "role_limits": "Role caps", "user_id": "Member", "display_name": "Display name", "slot_id": "Slot ID",
    "slot_name": "Slot", "waitlisted": "Waitlisted", "repeat": "Repeat", "days": "Weekdays",
    "post_ahead_min": "Post before (minutes)", "post_after_min": "Post after (minutes)", "next_start_ts": "Next occurrence",
    "until_ts": "Repeat until", "active": "Schedule active", "skip_ts": "Skipped dates",
    "source_event_id": "Cloned from event", "new_event_id": "New event", "slots_copied": "Slots copied",
    "attendees_copied": "Attendees copied", "independent_schedule": "Independent repeat schedule",
    "auto_delete_enabled": "Auto-delete enabled", "no_end_delete_after_min": "No-end delay after start (minutes)",
    "cleanup_at": "Cleanup time", "auto_delete_basis": "Cleanup measured from", "timezone": "Timezone",
    "manager_roles": "Manager roles", "event_channels": "Event channels",
}


def audit_value(key, value):
    if value is None:
        return "—"
    if key in ("start_ts", "end_ts", "post_at", "next_start_ts", "until_ts", "cleanup_at"):
        return f"<t:{int(value)}:F>"
    if key in ("days", "skip_ts", "allowed_roles", "roles", "role_limits") and isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            pass
    if key == "days" and isinstance(value, list):
        return ", ".join(DAY_NAMES[d] for d in value) or "None"
    if key == "user_id":
        return f"<@{value}>"
    if key == "channel_id":
        return f"<#{value}>"
    text = discord.utils.escape_mentions(discord.utils.escape_markdown(str(value)))
    text = " ".join(text.splitlines())
    return text[:117] + "…" if len(text) > 120 else text or "(empty)"


def audit_summary(row):
    before = json.loads(row["before_json"] or "{}")
    after = json.loads(row["after_json"] or "{}")
    keys = [key for key in dict.fromkeys([*before, *after]) if before.get(key) != after.get(key)]
    lines = []
    for key in keys[:5]:
        name = AUDIT_LABELS.get(key, key.replace("_", " ").title())
        if row["before_json"] and row["after_json"]:
            value = f"{audit_value(key, before.get(key))} → {audit_value(key, after.get(key))}"
        else:
            value = audit_value(key, after.get(key) if row["after_json"] else before.get(key))
        lines.append(f"**{name}:** {value}")
    if len(keys) > 5:
        lines.append(f"*{len(keys) - 5} more fields. Export history for full values.*")
    return "\n".join(lines)[:780]


class AuditHistory(discord.ui.View):
    def __init__(self, guild_id):
        super().__init__(timeout=PANEL_TIMEOUT)
        self.guild_id = guild_id
        self.page = 0
        self.max_id = 0
        self._inter = None
        self.snapshot()

    def snapshot(self):
        row = db.one("SELECT COALESCE(MAX(id), 0) AS id FROM event_audit WHERE guild_id=?", self.guild_id)
        self.max_id = row["id"]
        self.page = 0

    async def interaction_check(self, inter):
        if inter.guild_id != self.guild_id or not is_manager(inter.user):
            await send_ephemeral(inter, "Only this server's event managers can view event history.")
            return False
        return True

    def build(self):
        _, rows, total = read_history(db.c, self.guild_id, page=self.page, max_id=self.max_id)
        pages = max(1, (total + 4) // 5)
        embed = discord.Embed(title="📜 Event history",
                              description="Activity across all events in this server, including deleted events, repeat schedules and server settings.",
                              color=PANEL_COLOR)
        for row in rows:
            actor = (f"<@{row['actor_id']}>" if row["actor_id"] else "Bot / system")
            scope = (f"Event #{row['event_id']}" if row["event_id"] is not None else
                     f"Repeat schedule #{row['series_id']}" if row["series_id"] is not None else "Server settings")
            title = discord.utils.escape_markdown(row["event_title"] or "")[:100]
            value = (f"**{title}**\n" if title else "") + f"{actor} · <t:{row['created_at']}:F>\n" + audit_summary(row)
            embed.add_field(name=f"{row['action']} · {scope}", value=value[:1024], inline=False)
        if not rows:
            embed.description += "\n\nNo recorded changes yet. History starts with this update; earlier actions are unavailable."
        embed.set_footer(text=f"Page {self.page + 1}/{pages} · {total} records · Export includes full values and actor IDs")
        self.clear_items()
        button(self, "◀ Previous", self.turn_page(-1), style=discord.ButtonStyle.primary, disabled=self.page == 0)
        button(self, "Next ▶", self.turn_page(1), style=discord.ButtonStyle.primary, disabled=self.page + 1 >= pages)
        button(self, "Refresh", self.refresh_history, emoji="🔄")
        button(self, "Export history", self.export_history, emoji="📥", disabled=not total)
        close_button(self)
        return embed

    async def open(self, inter, *, replace=False):
        if not await self.interaction_check(inter):
            return
        self._inter = inter
        kw = dict(embed=self.build(), view=self, allowed_mentions=discord.AllowedMentions.none())
        if replace:  # takes the place of the message that was clicked
            msg = await replace_message(inter, **kw)

            async def remove():
                self.stop()
                await msg.delete()
            return remember_message(inter.user.id, remove)
        await dismiss_previous(inter.user.id)
        await inter.response.send_message(ephemeral=True, **kw)
        remember_message(inter.user.id, remover(inter, self))

    def turn_page(self, step):
        async def go(inter):
            self.page = max(0, self.page + step)
            await inter.response.edit_message(embed=self.build(), view=self, allowed_mentions=discord.AllowedMentions.none())
        return go

    async def refresh_history(self, inter):
        self.snapshot()
        await inter.response.edit_message(embed=self.build(), view=self, allowed_mentions=discord.AllowedMentions.none())

    async def export_history(self, inter):
        _, _, total = read_history(db.c, self.guild_id, max_id=self.max_id)
        _, rows, _ = read_history(db.c, self.guild_id, page_size=max(1, total), max_id=self.max_id)
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(["record_id", "time_utc", "actor_id", "actor_name", "event_id", "event_title", "series_id", "scope",
                         "action", "before_json", "after_json"])
        for row in rows:
            name = row["actor_name"]
            if name.lstrip().startswith(("=", "+", "-", "@")):
                name = "'" + name
            title = row["event_title"] or ""
            if title.lstrip().startswith(("=", "+", "-", "@")):
                title = "'" + title
            scope = "event" if row["event_id"] is not None else "series" if row["series_id"] is not None else "server"
            writer.writerow([row["id"], datetime.fromtimestamp(row["created_at"], ZoneInfo("UTC")).isoformat(),
                             row["actor_id"], name, row["event_id"], title, row["series_id"], scope, row["action"],
                             row["before_json"], row["after_json"]])
        payload = stream.getvalue().encode("utf-8-sig")
        if len(payload) > min(8 * 1024 * 1024, inter.guild.filesize_limit):
            raise UserError("This export is too large to attach. Use the history pages to review it.")
        await inter.response.send_message(file=discord.File(io.BytesIO(payload), filename="event-history.csv"),
                                          ephemeral=True)

    async def on_timeout(self):
        if self._inter:
            try:
                await self._inter.delete_original_response()
            except discord.HTTPException:
                pass

    async def on_error(self, inter, error, item):
        await report_error(inter, error)


# =========================================================================== #
# Signup activity export
# =========================================================================== #
def csv_safe(value):
    text = "" if value is None else str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def export_signup_csv(guild_id: int, event_id: Optional[int] = None) -> tuple[bytes, int]:
    capture_started_rosters(db.c)
    if event_id is not None:
        ev = db.event(event_id)
        saved = db.one("SELECT 1 FROM event_start_rosters WHERE guild_id=? AND event_id=?", guild_id, event_id)
        if not saved and (not ev or ev["guild_id"] != guild_id or ev["status"] == "tpl"):
            raise UserError("That event is not available in this server.")
    rows = read_start_rosters(db.c, guild_id, event_id)
    tz = db.tz(guild_id)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["event_id", "event_name", "event_start", "timezone", "member_id", "member_name", "slot"])
    for row in rows:
        writer.writerow([row["event_id"], csv_safe(row["title"]), datetime.fromtimestamp(row["start_ts"], tz).isoformat(),
                         tz.key, row["user_id"], csv_safe(row["display_name"]), csv_safe(row["slot_name"])])
    return stream.getvalue().encode("utf-8-sig"), len(rows)


async def send_signup_export(inter, event_id=None):
    if not is_manager(inter.user):
        return await send_ephemeral(inter, not_manager_msg(inter.guild))
    await inter.response.defer(ephemeral=True, thinking=True)
    payload, count = export_signup_csv(inter.guild_id, event_id)
    if not count:
        return await inter.followup.send("No start-time signups to export yet. A roster is saved when each event "
                                        "starts, with the people confirmed at that moment.", ephemeral=True,
                                        view=close_view())
    filename = f"event-{event_id}-signups.csv" if event_id is not None else "event-signups.csv"
    max_size = min(8 * 1024 * 1024, inter.guild.filesize_limit)
    if len(payload) > max_size:
        compressed = io.BytesIO()
        with zipfile.ZipFile(compressed, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(filename, payload)
        payload = compressed.getvalue()
        filename = filename[:-4] + ".zip"
    if len(payload) > max_size:
        raise UserError("The full export is too large to attach. In /event-settings → Export signups, enter an event ID to export one event.")
    await inter.followup.send(f"Exported {count} signup records.",
                              file=discord.File(io.BytesIO(payload), filename=filename), ephemeral=True,
                              view=close_view())


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
