"""/event-scheduled: upcoming events and repeat previews."""
from __future__ import annotations

from .history import *  # noqa: F401,F403

# =========================================================================== #
# Upcoming schedule
# =========================================================================== #
def scheduled_entries(guild_id: int, *, manager=False, limit=50) -> list[dict]:
    """Read-only preview of posted events and, for managers, future posts/repeats."""
    now = int(time.time())
    statuses = "('open','scheduled')" if manager else "('open')"
    events = db.all(f"SELECT * FROM events WHERE guild_id=? AND status IN {statuses} AND needs_time=0 "
                    "AND end_ts>? ORDER BY start_ts", guild_id, now)
    entries = [dict(id=ev["id"], title=ev["title"], start_ts=ev["start_ts"], end_ts=ev["end_ts"],
                    channel_id=ev["channel_id"], post_at=ev["post_at"], preview=False,
                    status=ev["status"], url=jump_url(ev)) for ev in events if manager or ev["message_id"]]
    existing = {(ev["series_id"], ev["start_ts"]) for ev in events if ev["series_id"]}
    if manager:
        tz = db.tz(guild_id)
        for ser in db.all("SELECT * FROM series WHERE guild_id=? AND active=1 AND shadow=0", guild_id):
            source = db.event(ser["last_event_id"]) if ser["last_event_id"] else None
            if not source or source["status"] in ("draft", "tpl"):
                source = db.one("SELECT * FROM events WHERE guild_id=? AND series_id=? AND status NOT IN ('draft','tpl','edit') "
                                "ORDER BY start_ts DESC LIMIT 1", guild_id, ser["id"])
            if not source:
                continue
            days, skips = json.loads(ser["days"]), set(json.loads(ser["skip_ts"] or "[]"))
            start = ser["next_start_ts"]
            previous_end = source["end_ts"]
            duration = source["end_ts"] - source["start_ts"]
            count = 0
            while count < limit:
                if ser["until_ts"] and start > ser["until_ts"]:
                    break
                if start > now and start not in skips:
                    if (ser["id"], start) not in existing:
                        if ser["post_ahead_min"]:
                            post_at = start - ser["post_ahead_min"] * 60
                        else:
                            post_at = previous_end + (ser["post_after_min"] or 0) * 60
                            if count == 0 and source["status"] == "cancelled":
                                post_at = now
                        entries.append(dict(id=None, title=source["title"], start_ts=start,
                                            end_ts=start + duration, channel_id=source["channel_id"],
                                            post_at=post_at, status="repeat", preview=True, url=None))
                        count += 1
                    previous_end = start + duration
                    if count >= limit:
                        break
                start = next_occurrence(start, ser["repeat"], days, ser["anchor_dom"], tz)
    return sorted(entries, key=lambda e: (e["start_ts"], e["title"], e["id"] or 0))[:limit]


class ScheduledView(discord.ui.View):
    def __init__(self, inter):
        super().__init__(timeout=PANEL_TIMEOUT)
        self.guild_id, self.user_id = inter.guild_id, inter.user.id
        self.manager = is_manager(inter.user)
        self.page = 0
        self.entries = scheduled_entries(self.guild_id, manager=self.manager)

    async def interaction_check(self, inter):
        if inter.guild_id != self.guild_id or inter.user.id != self.user_id:
            await send_ephemeral(inter, "Run /event-scheduled to open your own schedule.")
            return False
        if self.manager and not is_manager(inter.user):
            await send_ephemeral(inter, "Your manager access changed. Run /event-scheduled again.")
            return False
        return True

    def build(self):
        now = int(time.time())
        pages = max(1, (len(self.entries) + 4) // 5)
        embed = discord.Embed(title="🗓️ Upcoming schedule", color=PANEL_COLOR,
                              description="Posted events, scheduled posts and planned repeats." if self.manager else
                                          "Upcoming posted events. Unposted schedules are visible to managers.")
        for entry in self.entries[self.page * 5:(self.page + 1) * 5]:
            status = "Planned repeat" if entry["preview"] else "Scheduled to post" if entry["status"] == "scheduled" else "Posted"
            prefix = f"#{entry['id']} · " if entry["id"] else ""
            lines = [f"**Starts:** <t:{entry['start_ts']}:F> (<t:{entry['start_ts']}:R>)",
                     f"**Channel:** <#{entry['channel_id']}> · **{status}**"]
            if entry["url"]:
                lines.append(f"[Open event]({entry['url']})")
            elif entry["post_at"] is not None:
                lines.append("**Posts:** " + ("Due now" if entry["post_at"] <= now else f"<t:{entry['post_at']}:F>"))
            else:
                lines.append("**Posts:** When published")
            embed.add_field(name=(prefix + entry["title"])[:256], value="\n".join(lines), inline=False)
        if not self.entries:
            embed.description += "\n\nNo upcoming events to show."
        embed.set_footer(text=f"Page {self.page + 1}/{pages} · Next {len(self.entries)} occurrences · Repeat previews may change")
        self.clear_items()
        button(self, "◀ Previous", self.turn_page(-1), style=discord.ButtonStyle.primary, disabled=self.page == 0)
        button(self, "Next ▶", self.turn_page(1), style=discord.ButtonStyle.primary, disabled=self.page + 1 >= pages)
        button(self, "Refresh", self.refresh_schedule, emoji="🔄")
        close_button(self)
        return embed

    def turn_page(self, step):
        async def go(inter):
            self.page = max(0, self.page + step)
            await inter.response.edit_message(embed=self.build(), view=self, allowed_mentions=discord.AllowedMentions.none())
        return go

    async def refresh_schedule(self, inter):
        self.entries = scheduled_entries(self.guild_id, manager=self.manager)
        self.page = 0
        await inter.response.edit_message(embed=self.build(), view=self, allowed_mentions=discord.AllowedMentions.none())

    async def on_error(self, inter, error, item):
        await report_error(inter, error)


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
