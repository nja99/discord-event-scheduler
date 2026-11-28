"""Manager panel: signup slots, role locks and role caps."""
from __future__ import annotations

from .panel_templates import *  # noqa: F401,F403


class SlotPages:
    """Slots page and single-slot page."""

    # ---- slots ------------------------------------------------------------
    def _page_slots(self):
        slots = db.slots(self.eid)
        if slots:
            sel = discord.ui.Select(placeholder="Pick a slot to edit…", row=0, options=[
                discord.SelectOption(label=f"{s['name']} ({s['max'] or '∞'})"[:100], value=str(s["id"]), emoji=s["emoji"] or None,
                                     description=(("🔒 role-locked " if json.loads(s["roles"]) else "") +
                                                  ("⚖️ role caps" if load_limits(s) else ""))[:100] or None)
                for s in slots])

            async def pick(inter):
                self.slot_id = int(sel.values[0])
                self.page = "slot"
                await self.show(inter, update_post=False)
            sel.callback = pick
            self.add_item(sel)
        names = list(all_templates(self.ev["guild_id"]))[:25]
        if names:
            tsel = discord.ui.Select(placeholder="Replace all slots with a template…", row=1,
                                     options=[discord.SelectOption(label=n[:100], value=n) for n in names])

            async def apply_tpl(inter):
                name = tsel.values[0]

                async def go(i):
                    signed = len(db.signups(self.oid))
                    w: list[str] = []
                    apply_template_slots(self.eid, all_templates(i.guild_id)[name], i.guild, w)
                    await self.show(i, f"✅ Slots replaced with **{name}**" + (f" ({signed} signups cleared)." if signed else ".")
                                    + "".join(f"\n⚠️ {x}" for x in w))
                signed = len(db.signups(self.oid))
                self.ask(f"Replace **all slots** with the **{name}** template?" +
                         (f"\n\n⚠️ This removes all **{signed}** current signups." if signed else ""),
                         "Replace slots", go, back="slots")
                await self.show(inter, update_post=False)
            tsel.callback = apply_tpl
            self.add_item(tsel)
        button(self, "Back", self.goto("main"), emoji="⬅️", row=2)
        button(self, "Add slot", self.add_slot, emoji="➕", style=discord.ButtonStyle.success, row=2,
               disabled=len(slots) >= MAX_SLOTS)

    def slot_order_preview(self) -> str:
        """The slots in post order, with the one being edited highlighted. Redrawn on every Up / Down."""
        slots = db.slots(self.eid)
        if not slots:
            return ""
        lines = []
        for n, s in enumerate(slots, 1):
            rsid = self.real_sid(s)
            taken = len(db.confirmed(rsid)) if rsid else 0
            text = f"{n}. {s['emoji'] + ' ' if s['emoji'] else ''}{s['name']} · {taken}/{s['max'] or '∞'}"
            if json.loads(s["roles"]):
                text += " · 🔒"
            if self.page == "slot" and s["id"] == self.slot_id:
                text = f"**▶ {text}**  ← editing"
            lines.append(text)
        out = "**Order on the post**\n" + "\n".join(lines)
        ch = self.changes()
        if ch and ch["reordered"] and not ch["slot_added"]:
            out += "\n-# New order. Press Save to apply it to the post."
        return out[:1900]

    def slot_fields(self, s=None):
        return [
            dict(key="name", label="Slot name", required=True, max=80, default=s["name"] if s else None,
                 placeholder="Healer"),
            dict(key="emoji", label="Emoji (optional)", max=100, default=s["emoji"] if s else None,
                 placeholder="🚩 / :triangular_flag_on_post: / :server_emoji:",
                 hint="One emoji character, a standard shortcut, or a server emoji name/code"),
            dict(key="max", label="Slots (max people, 0 = unlimited)", max=4, required=True,
                 default=str(s["max"]) if s else "0"),
        ]

    @staticmethod
    def parse_slot(values, guild=None):
        try:
            mx = int(values["max"])
            assert 0 <= mx <= 1000
        except (ValueError, AssertionError):
            raise UserError("Slots must be a number from 0 to 1000.")
        return values["name"][:80], check_emoji(values["emoji"], guild), mx

    async def add_slot(self, inter):
        async def submit(i, values):
            name, emoji, mx = self.parse_slot(values, i.guild)
            self.slot_id = db.add_slot(self.eid, name, emoji, mx)
            self.page = "slot"
            await self.show(i, f"✅ Added **{name}**. Now set who can join it (optional).")
        await inter.response.send_modal(FormModal("Add a slot", self.slot_fields(), submit))

    def _page_slot(self):
        s = db.slot(self.slot_id) if self.slot_id else None
        if not s or s["event_id"] != self.eid:
            self.page = "slots"
            return self._page_slots()
        button(self, "Name / Emoji / Slots", self.edit_slot, emoji="✏️", row=0)
        button(self, "Up", self.move_slot(-1), emoji="⬆️", row=0)
        button(self, "Down", self.move_slot(1), emoji="⬇️", row=0)
        button(self, "Remove", self.remove_slot, emoji="🗑️", style=discord.ButtonStyle.danger, row=4)
        button(self, "Back", self.goto("slots"), emoji="⬅️", row=4)

        req = json.loads(s["roles"])
        rsel = discord.ui.RoleSelect(placeholder="Who can pick this slot? (none selected = everyone)", min_values=0,
                                     max_values=10, row=1, default_values=[discord.Object(id=r) for r in req][:10])

        async def set_req(inter):
            ids = [r.id for r in rsel.values]
            db.update_slot(s["id"], roles=json.dumps(ids))
            await self.show(inter, f"✅ **{s['name']}** is now open to {role_mentions(ids) if ids else 'everyone'}.")
        rsel.callback = set_req
        self.add_item(rsel)

        csel = discord.ui.RoleSelect(placeholder="Add / change a role cap (e.g. max 5 Officers)…", min_values=1,
                                     max_values=1, row=2)

        async def set_cap(inter):
            role = csel.values[0]
            cur = load_limits(db.slot(s["id"])).get(role.id)

            async def submit(i, values):
                try:
                    mx = int(values["max"])
                    assert 0 <= mx <= 1000
                except (ValueError, AssertionError):
                    raise UserError("Enter a number from 0 to 1000.")
                limits = load_limits(db.slot(s["id"]))
                limits[role.id] = mx
                db.update_slot(s["id"], role_limits=json.dumps({str(k): v for k, v in limits.items()}))
                promoted = [] if self.staged else promote(self.eid, s["id"])
                await self.show(i, f"✅ **{s['name']}** allows at most **{mx}** {role.mention}.\n"
                                   f"-# Only people who join from now on are counted toward this cap.")
                await notify_promoted(self.eid, promoted)
            await inter.response.send_modal(FormModal(f"Cap for {role.name}", [
                dict(key="max", label=f"Max people with this role in {s['name']}"[:45], required=True, max=4,
                     default=str(cur) if cur is not None else None, placeholder="5")], submit))
        csel.callback = set_cap
        self.add_item(csel)

        limits = load_limits(s)
        if limits:
            guild = bot.get_guild(self.ev["guild_id"])
            opts = []
            for r, m in limits.items():
                role = guild.get_role(r) if guild else None
                opts.append(discord.SelectOption(label=f"Remove cap: {role.name if role else r} (max {m})"[:100], value=str(r)))
            dsel = discord.ui.Select(placeholder="Remove a role cap…", row=3, options=opts[:25])

            async def rm_cap(inter):
                limits2 = load_limits(db.slot(s["id"]))
                limits2.pop(int(dsel.values[0]), None)
                db.update_slot(s["id"], role_limits=json.dumps({str(k): v for k, v in limits2.items()}))
                promoted = [] if self.staged else promote(self.eid, s["id"])
                await self.show(inter, "✅ Cap removed.")
                await notify_promoted(self.eid, promoted)
            dsel.callback = rm_cap
            self.add_item(dsel)

    async def edit_slot(self, inter):
        s = db.slot(self.slot_id)

        async def submit(i, values):
            name, emoji, mx = self.parse_slot(values, i.guild)
            db.update_slot(s["id"], name=name, emoji=emoji, max=mx)
            promoted = [] if self.staged else promote(self.eid, s["id"])
            await self.show(i, f"✅ Slot updated." + (f" {len(promoted)} moved up from the waitlist." if promoted else ""))
            await notify_promoted(self.eid, promoted)
        await inter.response.send_modal(FormModal("Edit slot", self.slot_fields(s), submit))

    def move_slot(self, delta: int) -> Callback:
        async def cb(inter):
            ids = [x["id"] for x in db.slots(self.eid)]
            i = ids.index(self.slot_id)
            j = max(0, min(len(ids) - 1, i + delta))
            ids[i], ids[j] = ids[j], ids[i]
            for pos, sid in enumerate(ids):
                db.update_slot(sid, position=pos)
            await self.show(inter)
        return cb

    async def remove_slot(self, inter):
        s = db.slot(self.slot_id)
        rsid = self.real_sid(s)
        n = len(db.confirmed(rsid)) + len(db.waitlist(rsid)) if rsid else 0

        async def go(i):
            db.run("DELETE FROM slots WHERE id=?", s["id"])
            self.slot_id = None
            await self.show(i, f"🗑️ Removed **{s['name']}**.")
        self.ask(f"Remove the slot **{s['name']}**?" + (f"\n\n⚠️ **{n}** people in it will lose their signup"
                                                       + (" when you save." if self.staged else ".") if n else ""),
                 "Remove slot", go, back="slots")
        await self.show(inter, update_post=False)


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
