"""/event-settings: manager roles, timezone, channels, templates, auto-delete."""
from __future__ import annotations

from .schedule_view import *  # noqa: F401,F403

# =========================================================================== #
# /event-settings panel
# =========================================================================== #
COMMON_TZ = ["UTC", "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "America/Toronto",
             "America/Mexico_City", "America/Sao_Paulo", "Europe/London", "Europe/Paris", "Europe/Berlin",
             "Europe/Istanbul", "Europe/Moscow", "Asia/Dubai", "Asia/Kolkata", "Asia/Bangkok", "Asia/Jakarta",
             "Asia/Singapore", "Asia/Manila", "Asia/Shanghai", "Asia/Seoul", "Asia/Tokyo", "Australia/Sydney",
             "Pacific/Auckland"]


class SettingsPanel(discord.ui.LayoutView):
    """Server settings. Changes are held here until Save; Close throws them away."""

    def __init__(self, guild: discord.Guild):
        super().__init__(timeout=PANEL_TIMEOUT)
        self.gid = guild.id
        self.guild = guild
        self.notice = None
        self.confirm_close = False
        self._collect: Optional[list] = None
        self._bottom: list = []
        self.saved = self.current()
        self.draft = dict(self.saved)

    def current(self) -> dict:
        return dict(roles=db.manager_roles(self.gid), tz=db.tz(self.gid).key,
                    channels=db.event_channels(self.gid), cleanup=db.cleanup_settings(self.gid))

    @property
    def changed(self) -> bool:
        return self.draft != self.saved

    def add_item(self, item):
        if self._collect is None:  # the card itself
            return super().add_item(item)
        item.callback = audited_callback(item.callback)  # a menu or button being laid out in the card
        self._collect.append(item)
        return self

    async def interaction_check(self, inter):
        if inter.guild_id != self.gid or not is_manager(inter.user):
            await send_ephemeral(inter, not_manager_msg(inter.guild))
            return False
        return True

    async def on_error(self, inter, error, item):
        await report_error(inter, error)

    def text(self) -> str:
        d = self.draft
        picked = d["roles"]
        by_perm = [r for r in manager_roles_by_permission(self.guild) if r.id not in picked]
        who = (f"**Picked here:** {role_mentions(picked) if picked else 'none'}\n"
               f"**By Discord permission** ({MANAGER_PERMS}): "
               f"{' '.join(r.mention for r in reversed(by_perm)) if by_perm else 'none'}"
               + (f"\n**Server owner:** <@{self.guild.owner_id}>" if self.guild.owner_id else ""))
        e = ("## ⚙️ Event bot settings\n" + (
            f"**Timezone:** `{tz_label(d['tz'])}` (used when you type times like `20:00`)\n"
            f"\n__**Who can manage events**__\n{who}\n"
            f"-# Managers can use all the event commands and ⚙️ Manage on posts. "
            f"Everyone else can only join and leave.\n\n"
            f"**Event channels:** {', '.join(f'<#{c}>' for c in d['channels']) or 'any channel'}\n"
            f"-# When set, `/event-create` only works in these channels and events can't be moved elsewhere.\n"
            f"**Templates:** {', '.join(all_templates(self.gid))}\n"
            f"-# Change one with **Edit a template…**, or make one with **🆕 New Template**. Templates save on their own.\n\n"
            f"{cleanup_label(d['cleanup'])}\n"
            "-# Deletes the event post, linked thread and calendar entry. History is kept."))
        extra = []
        if self.confirm_close:
            extra.append("### ⚠️ Unsaved changes\nClose and throw your changes away?")
        elif self.changed:
            warn = ""
            if d["cleanup"] != self.saved["cleanup"] and d["cleanup"]["auto_delete_enabled"]:
                warn = ("\n⚠️ Auto-delete applies to existing and future events; overdue posts and their threads "
                        "are removed on the next check.")
            extra.append("✏️ **Unsaved changes.** Press **Save** to apply them." + warn)
        if self.notice:
            extra.append(f"> {self.notice}")
        return "\n\n".join([e] + extra)[:3900]

    def build(self):
        self.clear_items()
        self._collect, self._bottom = [], []
        try:
            self._items()
        finally:
            items, self._collect = self._collect, None
        rows: dict[int, list] = {}
        for it in items:
            r = it.row or 0
            it.row = None
            rows.setdefault(r, []).append(it)
        body = [discord.ui.ActionRow(*rows[r]) for r in sorted(rows)]
        if self._bottom:  # Save · Close on their own row
            body.append(discord.ui.ActionRow(*self._bottom))
        self.add_item(discord.ui.Container(discord.ui.TextDisplay(self.text()), discord.ui.Separator(), *body,
                                           accent_colour=0xED4245 if self.confirm_close else PANEL_COLOR))

    def _footer(self, label, cb, **kw):
        b = discord.ui.Button(label=label, **kw)
        b.callback = audited_callback(cb)
        self._bottom.append(b)

    def _items(self):
        if self.confirm_close:
            async def discard(inter):
                self.stop()
                await close_message(inter)

            async def back(inter):
                self.confirm_close = False
                await self.show(inter)
            button(self, "Close without saving", discard, emoji=CLOSE_EMOJI, style=discord.ButtonStyle.danger, row=0)
            button(self, "Save", self.save, emoji="💾", style=discord.ButtonStyle.success, row=0)
            button(self, "Go back", back, row=0)
            return

        rsel = discord.ui.RoleSelect(placeholder="Manager roles (can use the event commands)", min_values=0,
                                     max_values=10, row=0,
                                     default_values=[discord.Object(id=r) for r in self.draft["roles"]][:10])

        async def set_roles(inter):
            self.draft["roles"] = [r.id for r in rsel.values]
            await self.show(inter)
        rsel.callback = set_roles
        self.add_item(rsel)

        cur = self.draft["tz"]
        zones = COMMON_TZ if cur in COMMON_TZ else [cur] + COMMON_TZ[:23]
        tsel = discord.ui.Select(placeholder="Timezone", row=1, options=[
            discord.SelectOption(label=tz_label(z)[:100], value=z, default=z == cur) for z in zones] +
            [discord.SelectOption(label="Other… (type a city or GMT+8)", value="__other", emoji="⌨️")])

        async def set_tz(inter):
            v = tsel.values[0]
            if v != "__other":
                self.draft["tz"] = v
                return await self.show(inter)

            async def submit(i, values):
                self.draft["tz"] = normalize_tz(values["tz"])
                await self.show(i)
            await inter.response.send_modal(FormModal("Timezone", [dict(
                key="tz", label="City or offset", required=True, max=60,
                placeholder="Asia/Manila  or  GMT+8")], submit))
        tsel.callback = set_tz
        self.add_item(tsel)

        names = list(all_templates(self.gid))[:25]
        if names:
            esel = discord.ui.Select(placeholder="Edit a template…", row=2, options=[
                discord.SelectOption(label=n, value=n, emoji="🧩") for n in names])

            async def pick_tpl(inter):
                await self.open_template(inter, esel.values[0])
            esel.callback = pick_tpl
            self.add_item(esel)

        chsel = discord.ui.ChannelSelect(placeholder="Event channels (none selected = any channel)", min_values=0,
                                         max_values=25, row=3,
                                         channel_types=[discord.ChannelType.text, discord.ChannelType.news],
                                         default_values=[discord.Object(id=c) for c in self.draft["channels"]][:25])

        async def set_chans(inter):
            self.draft["channels"] = [c.id for c in chsel.values]
            await self.show(inter)
        chsel.callback = set_chans
        self.add_item(chsel)

        button(self, "New Template", self.new_template, emoji="🆕", row=4)
        button(self, "Auto-delete", self.edit_cleanup, emoji="🧹", row=4)
        button(self, "Event history", self.open_history, emoji="📜", row=4)
        button(self, "Export signups", self.export_signups, emoji="📥", row=4)
        self._footer("Save", self.save, emoji="💾", style=discord.ButtonStyle.success)
        self._footer("Close", self.close, emoji=CLOSE_EMOJI, style=discord.ButtonStyle.danger)

    async def new_template(self, inter):
        async def submit(i, values):
            name = values["name"].lower().strip()[:50]
            if name in all_templates(i.guild_id):
                raise UserError(f"A template called **{name}** already exists. Pick it under Edit a template….")
            await self.open_template(i, name, blank=True)
        await inter.response.send_modal(FormModal("New template", [
            dict(key="name", label="Template name", required=True, max=50, placeholder="raid")], submit))

    async def open_template(self, inter, name, blank=False):
        replace = not self.changed
        if replace:
            self.stop()
        await open_template_editor(inter, name, blank=blank, replace=replace)

    async def save(self, inter):
        d, s = self.draft, self.saved
        if d["roles"] != s["roles"]:
            db.set_manager_roles(self.gid, d["roles"])
        if d["tz"] != s["tz"]:
            db.set_tz(self.gid, d["tz"])
        if d["channels"] != s["channels"]:
            db.set_event_channels(self.gid, d["channels"])
        if d["cleanup"] != s["cleanup"]:
            c = d["cleanup"]
            db.set_cleanup(self.gid, enabled=c["auto_delete_enabled"], after_end=c["delete_after_min"],
                           after_start=c["no_end_delete_after_min"])
        text = "💾 Settings saved." if self.changed else "💾 Nothing to save, no changes were made."
        self.stop()
        done = discord.ui.LayoutView()
        done.add_item(discord.ui.Container(discord.ui.TextDisplay(text), accent_colour=PANEL_COLOR))
        await inter.response.edit_message(view=done)
        dismiss_later(inter, DISMISS_CLOSED)

    async def close(self, inter):
        if self.changed:
            self.confirm_close = True
            return await self.show(inter)
        self.stop()
        await close_message(inter)

    async def open_history(self, inter):
        replace = not self.changed  # settings close when you move on, unless there's something to save
        if replace:
            self.stop()
        await AuditHistory(self.gid).open(inter, replace=replace)

    async def export_signups(self, inter):
        async def submit(i, values):
            raw = values["event_id"].strip()
            if raw and (not raw.isdecimal() or int(raw) <= 0):
                raise UserError("Enter an event number, or leave it blank to export all saved start-time rosters.")
            await send_signup_export(i, int(raw) if raw else None)
        await inter.response.send_modal(FormModal("Export signup activity", [dict(
            key="event_id", label="Event ID (blank = all events)", max=20, placeholder="123",
            hint="Only confirmed signups captured at event start; later changes do not alter exports")], submit))

    async def edit_cleanup(self, inter):
        current = self.draft["cleanup"]

        async def submit(i, values):
            if not await self.interaction_check(i):
                return
            self.draft["cleanup"] = dict(auto_delete_enabled=int(values["enabled"] == "on"),
                                         delete_after_min=parse_cleanup_delay(values["after_end"]),
                                         no_end_delete_after_min=parse_cleanup_delay(values["after_start"]))
            await self.show(i)

        await inter.response.send_modal(FormModal("Server auto-delete", [
            dict(key="enabled", label="Auto-delete", kind="select", required=True,
                 options=[("off", "Off", "Keep event posts and threads"), ("on", "On", "Apply the timers below to all events")],
                 default="on" if current["auto_delete_enabled"] else "off"),
            dict(key="after_end", label="With end time: delay after end", max=12,
                 default="off" if current["delete_after_min"] is None else fmt_hm(current["delete_after_min"]),
                 placeholder="0m / 30m / 2h / 1d / off", hint="Applies only to events with an end time. off = keep them"),
            dict(key="after_start", label="No end time: delay after start", max=12,
                 default="off" if current["no_end_delete_after_min"] is None else fmt_hm(current["no_end_delete_after_min"]),
                 placeholder="2h", hint="Default: 2h after start. This timer is independent of the end-time delay"),
        ], submit))

    async def show(self, inter, notice=None):
        self.notice = notice
        self.build()
        await inter.response.edit_message(view=self)


async def open_template_editor(inter: discord.Interaction, name: str, blank=False, replace=False):
    """Load a template into a hidden 'tpl' event and open the card editor on it."""
    tpl = {"slots": [], "reminder": 15} if blank else all_templates(inter.guild_id).get(name)
    if tpl is None:
        raise UserError(f"Template `{name}` not found.")
    now = int(time.time())
    with without_audit():
        eid, warnings = create_draft(inter.guild, inter.channel_id, inter.user.id,
                                     dict(title=name, start_ts=now + 86400, end_ts=now + 93600), tpl)
        db.update_event(eid, status="tpl", description=tpl.get("description"))
    panel = Panel(eid)
    panel.notice = ("New template. Add slots with Edit next to Signup options, then press Save." if blank
                    else None)
    if warnings:
        panel.notice = (panel.notice or "") + "".join(f"\n⚠️ {w}" for w in warnings)
    await panel.open(inter, replace=replace)


@bot.tree.command(name="event-settings", description="Manager roles, timezone and templates")
@app_commands.guild_only()
async def event_settings(inter: discord.Interaction):
    if not is_manager(inter.user):
        return await send_ephemeral(inter, not_manager_msg(inter.guild))
    panel = SettingsPanel(inter.guild)
    panel.build()
    await dismiss_previous(inter.user.id)
    await inter.response.send_message(view=panel, ephemeral=True)
    remember_message(inter.user.id, remover(inter, panel))


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
