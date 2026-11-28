"""Manager panel: the template editor."""
from __future__ import annotations

from .panel_save import *  # noqa: F401,F403


class TemplatePages:
    """Editing a template (a hidden event row with status 'tpl', never posted)."""

    # ---- template editor (an event row with status 'tpl', never posted) ----
    def _template_card(self) -> discord.ui.Container:
        ev = self.ev
        S = lambda text, btn: discord.ui.Section(discord.ui.TextDisplay(text[:3900]), accessory=btn)  # noqa: E731
        edit = lambda cb: self._btn("Edit", cb)  # noqa: E731
        parts: list = []
        if self.notice:
            parts.append(discord.ui.TextDisplay(f"> {self.notice}"[:1900]))
        parts.append(S(f"## 🧩 Template: {ev['title']}\n" + (ev["description"] or "-# No description"),
                       edit(self.edit_details)))
        parts.append(discord.ui.TextDisplay("-# A template saves slots, locks, caps, reminder, mentions, who can sign up "
                                            "and the waitlist setting. Pick it in `/event-create`."))
        parts.append(discord.ui.Separator())
        parts.append(S(f"**Event mentions**\n{ev['ping'] or 'Nobody'}", edit(self.goto("audience"))))
        who = {v: l for v, l, *_ in REMIND_TARGETS}.get(ev["remind_target"] or "signups", "everyone signed up")
        rem = f"{fmt_minutes(ev['reminder_min'])} before · {who.lower()}" if ev["reminder_min"] else "Off"
        parts.append(S(f"**Reminders**\n{rem}", edit(self.goto("schedule"))))
        open_to = json.loads(ev["allowed_roles"])
        if ev["no_signup"]:
            parts.append(S("**Signups**\n📢 Off · announcement only", edit(self.goto("audience"))))
        else:
            parts.append(S(f"**Signups**\nOn · {role_mentions(open_to) + ' only' if open_to else 'Anyone'} · "
                           f"{'waitlist on' if ev['waitlist'] else 'no waitlist'}", edit(self.goto("audience"))))
        lines = []
        for sl in db.slots(self.eid):
            bits = [f"{sl['emoji'] + ' ' if sl['emoji'] else ''}{sl['name']}", f"max {sl['max'] or '∞'}"]
            req = json.loads(sl["roles"])
            if req:
                bits.append(f"{role_mentions(req)} only")
            limits = load_limits(sl)
            if limits:
                bits.append("max " + ", ".join(f"{m} <@&{r}>" for r, m in limits.items()))
            lines.append(" · ".join(bits))
        if not ev["no_signup"]:
            parts.append(S("**Signup options**\n" + ("\n".join(lines) if lines else "-# No slots yet"),
                           edit(self.goto("slots"))))
        parts += self._look_sections(S, edit, announcement=bool(ev["no_signup"]))
        parts.append(discord.ui.Separator())
        exists = ev["title"].lower() in all_templates(ev["guild_id"])
        parts.append(discord.ui.ActionRow(
            self._btn("Save", self.save_tpl, emoji="💾", style=discord.ButtonStyle.success),
            self._btn("Close", self.close_tpl, emoji=CLOSE_EMOJI, style=discord.ButtonStyle.danger),
            self._btn("Clone", self.clone_tpl, emoji="📋"),
            self._btn("Delete template", self.delete_tpl, emoji="🗑️", style=discord.ButtonStyle.danger,
                      disabled=not exists)))
        return discord.ui.Container(*parts, accent_colour=ev["color"] or PANEL_COLOR)

    def template_data(self) -> dict:
        ev = self.ev
        return {
            "slots": [{"name": s["name"], "emoji": s["emoji"], "max": s["max"], "roles": json.loads(s["roles"]),
                       "role_limits": {str(k): v for k, v in load_limits(s).items()}} for s in db.slots(self.eid)],
            "open_to": json.loads(ev["allowed_roles"]), "reminder": ev["reminder_min"], "ping": ev["ping"],
            "description": ev["description"], "waitlist": bool(ev["waitlist"]),
            "remind_target": ev["remind_target"], "color": ev["color"], "image_url": ev["image_url"], "attendee_role": ev["attendee_role"], "info": ev["info"], "announcement": bool(ev["no_signup"]),
        }

    async def _finish(self, inter, text):
        await delete_event(self.ev, inter.guild)
        done = discord.ui.LayoutView()
        done.add_item(discord.ui.Container(discord.ui.TextDisplay(text), accent_colour=PANEL_COLOR))
        await inter.response.edit_message(view=done)
        dismiss_later(inter, DISMISS_CLOSED)
        self.stop()

    async def save_tpl(self, inter):
        if not db.slots(self.eid) and not self.ev["no_signup"]:
            raise UserError("Add at least one slot first (Edit next to Signup options), or turn signups off.")
        name = self.ev["title"].lower()[:50]
        db.save_template(inter.guild_id, name, self.template_data())
        await self._finish(inter, f"💾 Saved template **{name}**. Use it with `/event-create template:{name}`.")

    async def close_tpl(self, inter):
        """Close = dismiss the editor; nothing is saved."""
        await delete_event(self.ev, inter.guild)
        self.stop()
        await close_message(inter)

    async def clone_tpl(self, inter):
        old = self.ev["title"].lower()

        async def submit(i, values):
            new = values["name"].lower().strip()[:50]
            if new in all_templates(i.guild_id):
                raise UserError(f"A template called **{new}** already exists. Pick another name.")
            if not db.slots(self.eid) and not self.ev["no_signup"]:
                raise UserError("Add at least one slot first, or turn signups off.")
            db.save_template(i.guild_id, new, self.template_data())
            db.update_event(self.eid, title=new)
            await self.show(i, f"📋 Cloned **{old}** as **{new}**. You're now editing **{new}**; "
                               f"**{old}** is unchanged. Press Save after any changes.", update_post=False)
        await inter.response.send_modal(FormModal("Clone template", [dict(
            key="name", label="Name for the clone", required=True, max=50, placeholder=f"{old}-2",
            default=f"{old}-copy"[:50])], submit))

    async def delete_tpl(self, inter):
        name = self.ev["title"].lower()

        async def go(i):
            if name in BUILTIN_TEMPLATES:
                db.save_template(i.guild_id, name, {"_deleted": True})
            else:
                db.delete_template(i.guild_id, name)
            await self._finish(i, f"🗑️ Deleted template **{name}**.")
        self.ask(f"Delete the template **{name}**? Events already made from it aren't affected.", "Delete template", go)
        await self.show(inter, update_post=False)


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
