"""Slash commands."""
from __future__ import annotations

from .settings_panel import *  # noqa: F401,F403

# =========================================================================== #
# Slash commands
# =========================================================================== #
async def ac_template(inter: discord.Interaction, current: str):
    if not is_manager(inter.user):
        return []
    return [app_commands.Choice(name=n, value=n) for n in all_templates(inter.guild_id) if current.lower() in n.lower()][:25]


# Event history and signup exports open from /event-settings (Event history · Export signups).


@bot.tree.command(name="event-scheduled", description="Upcoming events and repeats, including post times")
@app_commands.guild_only()
async def event_scheduled_cmd(inter: discord.Interaction):
    if not is_manager(inter.user):
        return await send_ephemeral(inter, not_manager_msg(inter.guild))
    view = ScheduledView(inter)
    await dismiss_previous(inter.user.id)
    await inter.response.send_message(embed=view.build(), view=view, ephemeral=True,
                                      allowed_mentions=discord.AllowedMentions.none())
    remember_message(inter.user.id, remover(inter, view))


@bot.tree.command(name="event-create", description="Create a new event: type its name, then set it up in the panel")
@app_commands.describe(template="Slot layout to start from. You can change it later in the panel.")
@app_commands.autocomplete(template=ac_template)
@app_commands.guild_only()
async def create_event(inter: discord.Interaction, template: Optional[str] = None):
    if not is_manager(inter.user):
        return await send_ephemeral(inter, not_manager_msg(inter.guild))
    allowed = db.event_channels(inter.guild_id)
    if allowed and inter.channel_id not in allowed:
        return await send_ephemeral(inter, "📌 Events can only be created in " +
                                    ", ".join(f"<#{c}>" for c in allowed) + ". Run `/event-create` there.")
    tname = template or default_template(inter.guild_id)
    if tname and tname not in all_templates(inter.guild_id):
        return await send_ephemeral(inter, f"⚠️ Template `{tname}` not found.")
    tz = db.tz(inter.guild_id)

    async def submit(i: discord.Interaction, values):
        placeholder = int(time.time()) + 86400  # replaced when the manager sets the time
        eid, warnings = create_draft(i.guild, i.channel_id, i.user.id,
                                     dict(title=values["title"][:200], start_ts=placeholder,
                                          end_ts=placeholder + 7200, needs_time=1,
                                          creator_name=i.user.display_name[:80]), tname or {"slots": []})
        panel = Panel(eid)
        panel.fresh = True  # Close without Save deletes it
        panel.stage()
        panel.notice = ("📝 Draft created. **Next: press Edit next to Time** to set the start time and repeat days. "
                        "Then check the other sections and press **Publish** (or **Save** to finish later)." + "".join(f"\n⚠️ {w}" for w in warnings))
        panel.build()
        panel._inter = i
        await dismiss_previous(i.user.id)
        await i.response.send_message(view=panel, ephemeral=True)
        remember_message(i.user.id, panel.retire)

    await inter.response.send_modal(FormModal("Create event", name_fields(), submit))


@bot.tree.command(name="events", description="Upcoming events and drafts; pick one to manage it")
@app_commands.guild_only()
async def events_cmd(inter: discord.Interaction):
    manager = is_manager(inter.user)
    if not manager:
        return await send_ephemeral(inter, not_manager_msg(inter.guild))
    statuses = "('open','scheduled','draft')" if manager else "('open')"
    rows = db.all(f"SELECT * FROM events WHERE guild_id=? AND status IN {statuses} AND end_ts > ? "
                  f"ORDER BY start_ts LIMIT 25", inter.guild_id, int(time.time()))
    if not rows:
        return await send_ephemeral(inter, "No upcoming events." + (" Create one with `/event-create`." if manager else ""))
    lines = []
    for r in rows:
        n = sum(1 for s in db.signups(r["id"]) if not s["waitlisted"])
        tag = {"draft": " · 📝 draft", "scheduled": f" · 🗓️ posts <t:{r['post_at']}:R>"}.get(r["status"], "")
        rep = " 🔁" if active_series(r) else ""
        name = f"[{r['title']}]({jump_url(r)})" if r["message_id"] else r["title"]
        lines.append(f"**#{r['id']}** {name}{rep} — <t:{r['start_ts']}:F> (<t:{r['start_ts']}:R>) · {n} signed up{tag}")
    embed = discord.Embed(title="📅 Upcoming events", description="\n".join(lines)[:4000], color=PANEL_COLOR)
    view = None
    if manager:
        view = discord.ui.View(timeout=PANEL_TIMEOUT)
        sel = discord.ui.Select(placeholder="Manage an event…", options=[
            discord.SelectOption(label=f"#{r['id']} {r['title']}"[:100], value=str(r["id"]),
                                 description=datetime.fromtimestamp(r["start_ts"], db.tz(inter.guild_id))
                                 .strftime("%a %b %d, %H:%M") + f" · {r['status']}") for r in rows])

        async def pick(i):
            await Panel(int(sel.values[0])).open(i)
            try:  # the list has done its job
                await inter.delete_original_response()
            except discord.HTTPException:
                pass
        sel.callback = pick
        view.add_item(sel)
        close_button(view)
    await dismiss_previous(inter.user.id)
    await inter.response.send_message(embed=embed, view=view or discord.utils.MISSING, ephemeral=True)
    remember_message(inter.user.id, remover(inter, view))
    dismiss_later(inter, DISMISS_LIST)


@bot.tree.command(name="my-events", description="Events you're signed up for")
@app_commands.guild_only()
async def my_events(inter: discord.Interaction):
    rows = db.all("""SELECT e.*, s.name AS slot_name, g.waitlisted FROM signups g JOIN events e ON e.id=g.event_id
                     JOIN slots s ON s.id=g.slot_id WHERE g.user_id=? AND e.guild_id=? AND e.status='open'
                     ORDER BY e.start_ts""", inter.user.id, inter.guild_id)
    if not rows:
        return await send_ephemeral(inter, "You're not signed up for any upcoming events.")
    lines = [f"**{r['title']}** — <t:{r['start_ts']}:F> (<t:{r['start_ts']}:R>) · "
             f"{'⏳ waitlist for ' if r['waitlisted'] else ''}**{r['slot_name']}**"
             + (f" · [post]({jump_url(r)})" if r["message_id"] else "") for r in rows]
    await dismiss_previous(inter.user.id)
    view = close_view()
    await send_ephemeral(inter, "\n".join(lines)[:2000], view=view)
    remember_message(inter.user.id, remover(inter, view))


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
