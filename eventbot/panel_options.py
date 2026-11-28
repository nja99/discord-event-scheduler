"""Manager panel: reminders, the Edit Series page, and channel, mentions and who can sign up."""
from __future__ import annotations

from .panel_slots import *  # noqa: F401,F403


class OptionPages:
    """Reminders page, Edit Series page and the Channel & mentions page."""

    # ---- reminders ---------------------------------------------------------
    def _page_schedule(self):
        ev = self.ev
        rem = discord.ui.Select(placeholder="Reminder", row=0, options=[
            discord.SelectOption(label="No reminder" if m == 0 else f"Reminder {fmt_minutes(m)} before the start",
                                 value=str(m), default=(m == ev["reminder_min"]), emoji="🔕" if m == 0 else "⏰")
            for m in REMINDER_CHOICES])

        async def set_rem(inter):
            db.update_event(self.eid, reminder_min=int(rem.values[0]), reminded=0)
            await self.show(inter, "✅ Reminder updated.", update_post=False)
        rem.callback = set_rem
        self.add_item(rem)

        if ev["reminder_min"]:
            target = ev["remind_target"] or "signups"
            tsel = discord.ui.Select(placeholder="Who the reminder pings", row=1, options=[
                discord.SelectOption(label=lbl, value=val, description=desc, default=(val == target), emoji=emo)
                for val, lbl, desc, emo in REMIND_TARGETS])

            async def set_target(inter):
                db.update_event(self.eid, remind_target=tsel.values[0])
                await self.show(inter, "✅ Reminder will ping " + dict((v, l) for v, l, *_ in REMIND_TARGETS)[tsel.values[0]].lower()
                                + ".", update_post=False)
            tsel.callback = set_target
            self.add_item(tsel)

        button(self, "Back", self.goto("main"), emoji="⬅️", row=2)

    # ---- edit series (More → Edit Series) -----------------------------------
    def _page_series(self):
        ev = self.ev
        ser = db.series(ev["series_id"])
        repeating = bool(ser and (ser["active"] or ev["status"] == "draft"))
        cur = ser["repeat"] if repeating else "once"
        tz = db.tz(ev["guild_id"])

        if cur == "daily":
            cur = "weekly"  # all seven days ticked
        rep = discord.ui.Select(placeholder="How often?", row=0, options=[
            discord.SelectOption(label=lbl, value=val, default=(val == cur), emoji="🔁" if val != "once" else "1️⃣",
                                 description="Pick the days with Time & days" if val == "weekly" else None)
            for val, lbl in REPEAT_LABEL.items() if val != "daily"])

        async def set_rep(inter):
            v = rep.values[0]
            if v == "once" and repeating and self.live:
                async def go(i):
                    set_repeat(self.ev, tz, repeat="once")
                    await self.show(i, "⏹️ It won't repeat anymore. This event stays up.")
                self.ask("Stop repeating? This event stays up, but no new ones will be posted.", "Stop repeating",
                         go, back="series")
                return await self.show(inter, update_post=False)
            set_repeat(self.ev, tz, repeat=v)
            await self.show(inter, f"✅ Repeat set to **{REPEAT_LABEL[v]}**.")
        rep.callback = set_rep
        self.add_item(rep)

        button(self, "Time & days", self.edit_time, emoji="🕒", row=2)
        if repeating:
            button(self, "Repeat until…", self.set_until, emoji="📅", row=2)
        button(self, "Back", self.goto("more"), emoji="⬅️", row=2)
        if repeating:
            ser2 = skip_past_cancelled(ser, tz) if ser["active"] else ser
            skips = set(json.loads(ser2["skip_ts"] or "[]"))
            dates = upcoming_dates(ser2, tz)
            if dates:
                csel = discord.ui.Select(placeholder="Cancel one upcoming date…", row=1, options=[
                    discord.SelectOption(
                        label=("Restore " if ts in skips else "Cancel ") +
                              datetime.fromtimestamp(ts, tz).strftime("%a %d %b %Y, %H:%M"),
                        value=str(ts), emoji="↩️" if ts in skips else "✖️",
                        description="Cancelled. Pick to bring it back" if ts in skips else "Won't be posted")
                    for ts in dates])

                def set_skips(sk):
                    db.update_series(ser["id"], skip_ts=json.dumps(sorted(sk)))
                    real = self.base and self.base["series"]
                    if real and db.series(real["id"]):  # cancelling a date isn't an unsaved edit
                        db.update_series(real["id"], skip_ts=json.dumps(sorted(sk)))
                        self.base["series"]["skip_ts"] = json.dumps(sorted(sk))

                async def cancel_date(inter):
                    ts = int(csel.values[0])
                    cur = db.series(ser["id"])
                    sk = set(json.loads(cur["skip_ts"] or "[]"))
                    when = f"<t:{ts}:F>"
                    if ts in sk:
                        sk.discard(ts)
                        set_skips(sk)
                        return await self.show(inter, f"↩️ {when} is back on.", update_post=False)

                    async def go(i):
                        sk.add(ts)
                        set_skips(sk)
                        await self.show(i, f"✖️ {when} is cancelled. The series continues after it.", update_post=False)
                    self.ask(f"Cancel the event on {when}? It won't be posted. The other dates aren't affected.",
                             "Cancel that date", go, back="series")
                    await self.show(inter, update_post=False)
                csel.callback = cancel_date
                self.add_item(csel)


    async def set_until(self, inter):
        ev = self.ev
        tz = db.tz(ev["guild_id"])
        ser = db.series(ev["series_id"])

        async def submit(i, values):
            v = values["until"]
            if not v or v.lower() in ("none", "never"):
                until = None
            else:
                d = parse_date(v, tz)
                until = int(datetime(d.year, d.month, d.day, 23, 59, tzinfo=tz).timestamp())
            set_repeat(self.ev, tz, until=until)
            await self.show(i, f"✅ Repeats until <t:{until}:D>." if until else "✅ Repeats forever.")
        await inter.response.send_modal(FormModal("Repeat until", [dict(
            key="until", label="Last date (blank = forever)", max=30, placeholder="2027-03-01  /  1 Mar",
            default=datetime.fromtimestamp(ser["until_ts"], tz).strftime("%Y-%m-%d") if ser and ser["until_ts"] else None)],
            submit))

    async def skip_next(self, inter):
        ev = self.ev
        tz = db.tz(ev["guild_id"])
        ser = db.series(ev["series_id"])
        skipped = ser["next_start_ts"]

        async def go(i):
            nxt = next_occurrence(skipped, ser["repeat"], json.loads(ser["days"]), ser["anchor_dom"], tz)
            db.update_series(ser["id"], next_start_ts=nxt)
            await self.show(i, f"⏭️ Skipped <t:{skipped}:F>. The next one is <t:{nxt}:F>.", update_post=False)
        self.ask(f"Skip the occurrence on <t:{skipped}:F>? It won't be posted.", "Skip it", go, back="series")
        await self.show(inter, update_post=False)

    # ---- audience ---------------------------------------------------------
    def _page_audience(self):
        ev = self.ev
        is_tpl = ev["status"] == "tpl"
        csel = discord.ui.ChannelSelect(placeholder="Post in which channel?", row=0,
                                        channel_types=[discord.ChannelType.text, discord.ChannelType.news],
                                        default_values=[discord.Object(id=ev["channel_id"])])

        async def set_channel(inter):
            ch = csel.values[0]
            if ch.id == self.ev["channel_id"]:
                return await self.show(inter, update_post=False)
            allowed = db.event_channels(self.ev["guild_id"])
            if allowed and ch.id not in allowed:
                return await self.show(inter, "📌 Events are limited to " + ", ".join(f"<#{c}>" for c in allowed) +
                                       " (change this in `/event-settings`).", update_post=False)
            if not self.ev["message_id"]:
                db.update_event(self.eid, channel_id=ch.id)
                return await self.show(inter, f"✅ It will be posted in {ch.mention}.", update_post=False)
            if self.staged:
                db.update_event(self.eid, channel_id=ch.id)
                return await self.show(inter, f"✏️ The post moves to {ch.mention} when you save.", update_post=False)

            async def go(i):
                ev2 = self.ev
                await delete_post(ev2)
                db.update_event(self.eid, channel_id=ch.id)
                msg = await post_event(self.eid, await get_channel(ch.id))
                await self.show(i, f"✅ Moved to {msg.jump_url}", update_post=False)
            self.ask(f"Move the live post to {ch.mention}? The old message and its thread are deleted; signups are kept.",
                     "Move post", go, back="audience", style=discord.ButtonStyle.primary)
            await self.show(inter, update_post=False)
        csel.callback = set_channel
        if not is_tpl:
            self.add_item(csel)

        ping_roles, everyone = ping_parts(ev["ping"])
        psel = discord.ui.RoleSelect(placeholder="Ping these roles when it's posted", min_values=0, max_values=10,
                                     row=1, default_values=[discord.Object(id=r) for r in ping_roles][:10])

        async def set_ping(inter):
            _, ev_flag = ping_parts(self.ev["ping"])
            db.update_event(self.eid, ping=build_ping([r.id for r in psel.values], ev_flag))
            await self.show(inter, "✅ Ping updated (applies when it's posted).", update_post=False)
        psel.callback = set_ping
        self.add_item(psel)

        osel = discord.ui.RoleSelect(placeholder="Who can sign up? (none selected = everyone)", min_values=0,
                                     max_values=10, row=2,
                                     default_values=[discord.Object(id=r) for r in json.loads(ev["allowed_roles"])][:10])

        async def set_open(inter):
            ids = [r.id for r in osel.values]
            db.update_event(self.eid, allowed_roles=json.dumps(ids))
            await self.show(inter, f"✅ Signups open to {role_mentions(ids) if ids else 'everyone'}.")
        osel.callback = set_open
        self.add_item(osel)

        ON, OFF = discord.ButtonStyle.success, discord.ButtonStyle.danger
        roles_, flag = ping_parts(ev["ping"])

        def set_flag(target):
            async def cb(inter):
                r, cur = ping_parts(self.ev["ping"])
                db.update_event(self.eid, ping=build_ping(r, None if cur == target else target))
                await self.show(inter, update_post=False)
            return cb

        async def tog_signups(inter):
            if self.ev["no_signup"]:
                db.update_event(self.eid, no_signup=0)
                return await self.show(inter, "✅ Signups are on. Members get slot buttons on the post.")
            n = len(db.signups(self.oid))

            async def go(i):
                db.update_event(self.eid, no_signup=1)
                await self.show(i, "📢 This is now an announcement with no signup buttons.")
            if n and self.live:
                self.ask(f"Turn signups off? The post becomes an announcement, and the **{n}** current signups are "
                         f"hidden (turn signups back on to see them again).", "Turn off signups", go, back="audience")
                return await self.show(inter, update_post=False)
            await go(inter)

        async def tog_wait(inter):
            db.update_event(self.eid, waitlist=0 if self.ev["waitlist"] else 1)
            await self.show(inter)

        async def tog_native(inter):
            db.update_event(self.eid, native=0 if self.ev["native"] else 1)
            await self.show(inter, "Applies when the event is posted." if self.live else None, update_post=False)

        button(self, "Sign up", tog_signups, emoji="📝", style=OFF if ev["no_signup"] else ON, row=3)
        button(self, "Waitlist", tog_wait, emoji="⏳", style=ON if ev["waitlist"] else OFF, row=3,
               disabled=bool(ev["no_signup"]))
        if not is_tpl:
            button(self, "Calendar", tog_native, emoji="📅", style=ON if ev["native"] else OFF, row=3)
        button(self, "Back", self.goto("main"), emoji="⬅️", row=4)
        if flag:  # set by an older version; pings are now chosen as roles only
            button(self, f"Stop pinging {flag}", set_flag(flag), emoji="🔕", row=4)


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
