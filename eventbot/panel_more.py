"""Manager panel: attendees and the More menu (cancel, repost, clone, delete)."""
from __future__ import annotations

from .panel_options import *  # noqa: F401,F403


class MorePages:
    """Attendees page and More page. These act on the real event right away."""

    # ---- members ----------------------------------------------------------
    def _page_members(self):
        slots = db.slots(self.oid)
        if not slots:
            button(self, "Back", self.goto("main"), emoji="⬅️", row=0)
            return
        if self.member_slot not in [s["id"] for s in slots]:
            self.member_slot = slots[0]["id"]
        ssel = discord.ui.Select(placeholder="Slot to add people to", row=0, options=[
            discord.SelectOption(label=f"Add to: {s['name']}"[:100], value=str(s["id"]), emoji=s["emoji"] or None,
                                 default=s["id"] == self.member_slot) for s in slots])

        async def pick(inter):
            self.member_slot = int(ssel.values[0])
            await self.show(inter, update_post=False)
        ssel.callback = pick
        self.add_item(ssel)

        add = discord.ui.UserSelect(placeholder="Add people to that slot…", min_values=1, max_values=25, row=1)

        async def do_add(inter):
            slot = db.slot(self.member_slot)
            async with lock_for(self.oid):
                added, promoted = add_members_to_slot(self.oid, self.member_slot, add.values)
            if not added:
                return await self.show(inter, "No members were added.", update_post=False)
            note = f"✅ Added {', '.join(m.mention for m in added)} to **{slot['name']}**."
            if promoted:
                note += f" {len(promoted)} moved up from the waitlist."
            await self.show(inter, note)
            await refresh(self.oid)
            await notify_promoted(self.oid, promoted)
        add.callback = do_add
        self.add_item(add)

        rm = discord.ui.UserSelect(placeholder="Remove people from the event…", min_values=1, max_values=25, row=2)

        async def do_rm(inter):
            targets = [m for m in rm.values if db.signup(self.oid, m.id)]
            if not targets:
                return await self.show(inter, "None of them are signed up.", update_post=False)

            async def go(i):
                promoted, affected = [], set()
                async with lock_for(self.oid):
                    for m in targets:
                        cur = db.signup(self.oid, m.id)
                        db.remove_signup(self.oid, m.id)
                        if cur:
                            affected.add(cur["slot_id"])
                    for sid in sorted(affected):
                        promoted += promote(self.oid, sid)
                await self.show(i, f"🗑️ Removed {', '.join(m.mention for m in targets)}.")
                await refresh(self.oid)
                await notify_promoted(self.oid, promoted)
            self.ask(f"Remove {', '.join(m.mention for m in targets)} from this event?", "Remove", go, back="members")
            await self.show(inter, update_post=False)
        rm.callback = do_rm
        self.add_item(rm)

        button(self, "Back", self.goto("main"), emoji="⬅️", row=3)
        if self.real["message_id"]:
            async def ping_now(inter):
                n = await ping_signups(self.real, f"🔔 Reminder: **{self.real['title']}** starts <t:{self.real['start_ts']}:R>!")
                await self.show(inter, f"🔔 Pinged {n} people.", update_post=False)
            button(self, "Ping signups now", ping_now, emoji="🔔", row=3)

    # ---- more ---------------------------------------------------------------
    async def clone_draft(self, inter):
        async def submit(i, values):
            eid = clone_draft_event(self.oid, i.guild_id, i.user.id, i.user.display_name, values["title"])
            panel = type(self)(eid)
            panel.fresh = True
            panel.stage()
            panel.notice = (f"📋 Cloned event #{self.oid} as draft #{eid} (from its saved settings). Attendees start empty. "
                            "Review the time and settings, then publish. Its repeat schedule is independent.")
            panel.build()
            panel._inter = i
            await i.response.edit_message(view=panel)
            self.stop()
            remember_message(i.user.id, panel.retire)
        await inter.response.send_modal(FormModal("Clone event", [dict(
            key="title", label="Name of the new event", required=True, max=200,
            default=(self.ev["title"][:193] + " (copy)"),
            hint="Creates a draft with copied settings and empty signups")], submit))

    def _page_more(self):
        ev = self.ev
        ser = db.series(ev["series_id"])
        if ser and (ser["active"] or ev["status"] == "draft"):
            button(self, "Edit Series", self.goto("series"), emoji="🔁", style=discord.ButtonStyle.primary, row=0)
        if ev["status"] in ("open", "scheduled"):
            button(self, "Cancel Event", self.cancel_event, emoji="✖️", style=discord.ButtonStyle.danger, row=0)
        elif ev["status"] == "cancelled":
            button(self, "Reopen Event", self.reopen, emoji="↩️", style=discord.ButtonStyle.success, row=0)
        if ev["status"] != "draft":
            button(self, "Delete Event", self.delete, emoji="🗑️", style=discord.ButtonStyle.danger, row=0)
        else:
            button(self, "Delete Draft", self.discard, emoji="🗑️", style=discord.ButtonStyle.danger, row=0)
        if ev["message_id"]:
            button(self, "Repost", self.repost, emoji="📣", row=1)
        button(self, "Save Template", self.save_template, emoji="📄", row=1)
        button(self, "Clone Event", self.clone_draft, emoji="📋", row=1)
        button(self, "Back", self.goto("main"), emoji="⬅️", row=2)

    async def save_template(self, inter):
        async def submit(i, values):
            name = values["name"].lower()[:50]
            ev = self.ev
            data = {
                "slots": [{"name": s["name"], "emoji": s["emoji"], "max": s["max"], "roles": json.loads(s["roles"]),
                           "role_limits": {str(k): v for k, v in load_limits(s).items()}} for s in db.slots(self.eid)],
                "open_to": json.loads(ev["allowed_roles"]), "reminder": ev["reminder_min"], "ping": ev["ping"],
                "description": ev["description"], "waitlist": bool(ev["waitlist"]),
                "remind_target": ev["remind_target"], "color": ev["color"], "image_url": ev["image_url"], "attendee_role": ev["attendee_role"], "info": ev["info"], "announcement": bool(ev["no_signup"]),
            }

            async def go(j):
                db.save_template(j.guild_id, name, data)
                self.page = "more"
                await self.finish_action(j, f"📄 Saved template **{name}**. Pick it in `/event-create`.")
            if name in all_templates(i.guild_id):
                self.ask(f"A template called **{name}** already exists. Overwrite it?", "Overwrite", go, back="more")
                return await self.show(i, update_post=False)
            await go(i)
        await inter.response.send_modal(FormModal("Save Template", [
            dict(key="name", label="Template name", required=True, max=50, placeholder="raid")], submit))

    async def repost(self, inter):
        async def go(i):
            await delete_post(self.real)
            msg = await post_event(self.oid, await get_channel(self.real["channel_id"]))
            await self.finish_action(i, f"📣 Reposted: {msg.jump_url}", delay=DISMISS_PUBLISHED)
        self.ask("Repost this event? The old message and its thread are deleted and a new one is posted (signups are kept, "
                 "and the ping goes out again).", "Repost", go, back="more", style=discord.ButtonStyle.primary)
        await self.show(inter, update_post=False)

    async def cancel_event(self, inter):
        n = sum(1 for s in db.signups(self.oid) if not s["waitlisted"])

        async def go(i, notify=False):
            db.update_event(self.oid, status="cancelled")
            await self.finish_action(i, "✖️ Event cancelled.")
            await refresh(self.oid)
            await sync_native(self.oid, i.guild)
            if notify:
                real = self.real
                await ping_signups(real, f"✖️ **{real['title']}** (<t:{real['start_ts']}:F>) has been cancelled.")
        extra = ("Cancel & notify signups", lambda i: go(i, True)) if n and self.real["message_id"] else None
        ev = self.ev
        if active_series(ev):
            q = (f"Cancel only this event (<t:{ev['start_ts']}:F>)? The post is marked as cancelled.\n"
                 f"The series carries on: the next one (<t:{db.series(ev['series_id'])['next_start_ts']}:F>) is still posted.")
        else:
            q = "Cancel this event? The post is marked as cancelled and signups stop."
        self.ask(q, "Cancel Event", go, extra=extra, back="more")
        await self.show(inter, update_post=False)

    async def reopen(self, inter):
        if self.real["end_ts"] <= time.time():
            raise UserError("This event is already over. Change its time (and Save) first.")
        db.update_event(self.oid, status="open" if self.real["message_id"] else "draft")
        await self.finish_action(inter, "↩️ Event reopened.")
        await refresh(self.oid)

    async def delete(self, inter):
        ev = self.real
        n = len(db.signups(self.oid))

        async def go(i):
            self.unstage()
            await delete_event(self.real, i.guild)
            await self.show(i)
        q = f"**Permanently delete** event #{ev['id']} **{ev['title']}**?"
        if ev["message_id"]:
            q += "\nThe post and its reminder thread are removed from the channel."
        if n:
            q += f"\n⚠️ All **{n}** signups are lost."
        if active_series(ev):
            q += "\nThe schedule continues from the previous event if there is one. To end it, use More → Edit Series → How often → One time."
        q += "\n\nThis can't be undone."
        self.ask(q, "Delete forever", go, back="more")
        await self.show(inter, update_post=False)


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
