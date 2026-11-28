"""Buttons on the public post (they keep working after a restart)."""
from __future__ import annotations

from .render import *  # noqa: F401,F403

# =========================================================================== #
# Public buttons (persistent across restarts)
# =========================================================================== #
class SlotButton(discord.ui.DynamicItem[discord.ui.Button], template=r"evt:(?P<eid>\d+):(?P<slot>\d+|leave)"):
    def __init__(self, event_id: int, slot: str, *, label=None, emoji=None,
                 style=discord.ButtonStyle.primary, disabled=False):
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, disabled=disabled,
                                           custom_id=f"evt:{event_id}:{slot}"))
        self.event_id, self.slot = event_id, slot

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["eid"]), match["slot"])

    async def callback(self, inter: discord.Interaction):
        from .actions import notify_promoted, refresh, sync_roles  # imported here: actions uses these buttons
        eid = self.event_id
        async with lock_for(eid):
            ev = db.event(eid)
            if not ev:
                return await send_ephemeral(inter, "This event no longer exists.")
            if ev["no_signup"]:
                return await send_ephemeral(inter, "📢 This is an announcement, so there's nothing to sign up for.")
            if ev["status"] != "open":
                return await send_ephemeral(inter, "🔒 Signups for this event are closed.")
            if self.slot == "leave":
                res = do_leave(ev, inter.user)
            else:
                slot = db.slot(int(self.slot))
                if not slot or slot["event_id"] != eid:
                    return await send_ephemeral(inter, "That slot no longer exists.")
                res = do_join(ev, slot, inter.user)
        if res.confirm:
            await send_ephemeral(inter, res.msg, view=WaitlistConfirm(eid, int(self.slot)))
            if res.promoted:
                await refresh(eid)
                await notify_promoted(eid, res.promoted)
                await sync_roles(eid)
            return
        if not res.changed:
            return await send_ephemeral(inter, res.msg)
        await inter.response.edit_message(embed=render_embed(eid), view=public_view(eid))
        m = await inter.followup.send(res.msg, ephemeral=True, wait=True, allowed_mentions=discord.AllowedMentions.none())
        dismiss_later(inter, DISMISS_SIGNUP, m)
        await notify_promoted(eid, res.promoted)
        await sync_roles(eid)


class WaitlistConfirm(discord.ui.View):
    def __init__(self, eid: int, sid: int):
        super().__init__(timeout=120)
        self.eid, self.sid = eid, sid

    @discord.ui.button(label="Yes, join the waitlist", style=discord.ButtonStyle.danger, emoji="⏳")
    async def yes(self, inter: discord.Interaction, _):
        from .actions import notify_promoted, refresh  # imported here: actions uses these buttons
        async with lock_for(self.eid):
            ev, slot = db.event(self.eid), db.slot(self.sid)
            if not ev or not slot or ev["status"] != "open":
                return await inter.response.edit_message(content="This event is no longer open.", view=None)
            res = do_join(ev, slot, inter.user, force_waitlist=True)
        await inter.response.edit_message(content=res.msg, view=None)
        await refresh(self.eid)
        await notify_promoted(self.eid, res.promoted)

    @discord.ui.button(label="No, keep my spot", style=discord.ButtonStyle.primary, emoji="📌")
    async def no(self, inter: discord.Interaction, _):
        await inter.response.edit_message(content="📌 You kept your current spot.", view=None)


class ManageButton(discord.ui.DynamicItem[discord.ui.Button], template=r"mgr:(?P<eid>\d+)"):
    def __init__(self, event_id: int):
        super().__init__(discord.ui.Button(label="Manage", emoji="⚙️", style=discord.ButtonStyle.secondary,
                                           custom_id=f"mgr:{event_id}"))
        self.event_id = event_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["eid"]))

    async def callback(self, inter: discord.Interaction):
        from .panel import Panel  # imported here: panel uses these buttons
        if not is_manager(inter.user):
            return await send_ephemeral(inter, not_manager_msg(inter.guild))
        if not db.event(self.event_id):
            return await send_ephemeral(inter, "This event no longer exists.")
        await Panel(self.event_id).open(inter)




def public_view(event_id: int) -> discord.ui.View:
    ev = db.event(event_id)
    view = discord.ui.View(timeout=None)
    locked = ev["status"] != "open"
    for slot in ([] if ev["no_signup"] else db.slots(event_id)):
        # Grey, icon-only buttons; the slot's name and count are shown in the post above them.
        # A slot without an emoji keeps its name (Discord needs either an icon or a label).
        view.add_item(SlotButton(event_id, str(slot["id"]), label=None if slot["emoji"] else slot["name"][:80],
                                 emoji=slot["emoji"] or None, style=discord.ButtonStyle.secondary, disabled=locked))
    view.add_item(ManageButton(event_id))
    return view


bot.persistent_items += [SlotButton, ManageButton]


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
