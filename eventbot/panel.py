"""The manager panel: one card with an Edit button per section. Its pages live in the panel_* files."""
from __future__ import annotations

from .panel_more import *  # noqa: F401,F403


class Panel(SavePages, TemplatePages, SlotPages, OptionPages, MorePages, discord.ui.LayoutView):
    """Ephemeral control panel for one event, drawn as one card (Discord components v2).

    The main page is a list of sections, each with its own Edit button. Sub-pages are built by the
    _page_* methods, whose buttons and menus are collected and laid out as rows inside the card."""

    def __init__(self, event_id: int):
        super().__init__(timeout=PANEL_TIMEOUT)
        self.oid = event_id   # the real event
        self.eid = event_id   # what the panel edits: the real event, or its unsaved working copy
        self.base: Optional[dict] = None  # set while editing a live event's working copy
        self.save_scope = "this"
        self.fresh = False    # a brand-new event from /event-create or Clone: Close without Save deletes it
        self.scope_picked = False
        self.then_post = False
        self.page = "main"
        self.slot_id: Optional[int] = None
        self.member_slot: Optional[int] = None
        self.notice: Optional[str] = None
        self.confirm: Optional[dict] = None   # {"question", "label", "style", "action", "back", "extra"}
        self._collect: Optional[list] = None
        self.tdraft: Optional[dict] = None

    # ---- plumbing -------------------------------------------------------
    @property
    def staged(self) -> bool:
        return self.base is not None

    @property
    def ev(self):
        row = db.event(self.eid)
        if not self.staged or not row:
            return None if self.staged else row
        real = db.event(self.oid)
        if not real:
            return None
        d = dict(row)  # the working copy, with the real event's posting state
        d.update({k: real[k] for k in ("status", "message_id", "thread_id", "discord_event_id", "reminded", "ended")})
        d["_staged"] = True
        return d

    @property
    def real(self):
        return db.event(self.oid)

    def changes(self) -> Optional[dict]:
        return staged_changes(self.eid, self.base) if self.staged and db.event(self.eid) else None

    def real_sid(self, slot) -> Optional[int]:
        """The real slot behind a slot shown in the panel (None for a slot added but not saved yet)."""
        return slot["src_slot_id"] if self.staged else slot["id"]

    def stage(self):
        """Events are edited on a hidden copy; nothing changes until Save."""
        ev = db.event(self.oid)
        if ev and not self.staged and ev["status"] not in ("tpl", "edit"):
            self.eid, self.base = begin_edit(self.oid)

    def unstage(self):
        if self.staged:
            discard_edit(self.eid)
            self.eid, self.base = self.oid, None

    def stop(self):
        self.unstage()  # closing without Save throws unsaved changes away
        super().stop()

    @property
    def live(self) -> bool:
        ev = self.ev
        return bool(ev and ev["status"] not in ("draft", "tpl"))

    @property
    def is_tpl(self) -> bool:
        ev = self.ev
        return bool(ev and ev["status"] == "tpl")

    async def on_error(self, inter, error, item):
        await report_error(inter, error)

    async def interaction_check(self, inter):
        ev = self.ev
        if not ev or ev["guild_id"] != inter.guild_id:
            await send_ephemeral(inter, "This event is no longer available in this server.")
            return False
        if not is_manager(inter.user):
            await send_ephemeral(inter, not_manager_msg(inter.guild))
            return False
        return True

    def add_item(self, item):
        if self._collect is not None:  # a sub-page is being built: gather its buttons/menus
            item.callback = audited_callback(item.callback)
            self._collect.append(item)
            return self
        return super().add_item(item)

    def _btn(self, label, cb, *, style=discord.ButtonStyle.secondary, emoji=None, disabled=False):
        b = discord.ui.Button(label=label[:80], style=style, emoji=emoji, disabled=disabled)
        b.callback = audited_callback(cb)
        return b

    def build(self):
        self.clear_items()
        ev = self.ev
        if self.page == "main":
            card = self._main_card()
        else:
            self._collect = []
            try:
                getattr(self, f"_page_{self.page}")()
            finally:
                items, self._collect = self._collect, None
            rows: dict[int, list] = {}
            for it in items:
                r = it.row if it.row is not None else 0
                it.row = None
                rows.setdefault(r, []).append(it)
            if self.page == "confirm":
                head = [discord.ui.TextDisplay(f"### ⚠️ Please confirm\n{self.confirm['question']}"[:3900])]
            elif self.page == "save":
                head = [discord.ui.TextDisplay(f"### 💾 Save changes?\n{self.notice or ''}"[:3900])]
            elif self.page == "time":
                head = [discord.ui.TextDisplay(f"### 🕒 Time\n-# {ev['title']} · {PAGE_HINT['time']}\n"
                                               f"{self._time_preview()}")]
                if self.notice:
                    head.append(discord.ui.TextDisplay(f"> {self.notice}"[:1900]))
            else:
                head = [discord.ui.TextDisplay(f"### {PAGE_TITLE.get(self.page, '')}\n"
                                               f"-# {ev['title']} · {PAGE_HINT.get(self.page, '')}")]
                if self.notice:
                    head.append(discord.ui.TextDisplay(f"> {self.notice}"[:1900]))
                if self.page in ("slots", "slot") and (order := self.slot_order_preview()):
                    head.append(discord.ui.TextDisplay(order))
            body = [discord.ui.ActionRow(*rows[r]) for r in sorted(rows)]
            card = discord.ui.Container(*head, discord.ui.Separator(), *body,
                                        accent_colour=0xED4245 if self.page == "confirm" else
                                        0x57F287 if self.page == "save" else EMBED_COLOR)
        super().add_item(card)
        if row := self._bottom_row():
            super().add_item(row)

    async def open(self, inter: discord.Interaction, *, replace=False):
        """Show the panel. replace=True: it takes the place of the message that was clicked."""
        if not await self.interaction_check(inter):
            return
        self.stage()
        self.build()
        if replace:
            self._inter = None
            self._message = await replace_message(inter, view=self)
        else:
            await dismiss_previous(inter.user.id)
            self._inter = inter
            await inter.response.send_message(view=self, ephemeral=True)
        remember_message(inter.user.id, self.retire)

    async def retire(self):
        """Another bot message was opened: remove this one (unsaved changes are dropped)."""
        self.stop()
        inter = getattr(self, "_inter", None)
        if inter:
            await inter.delete_original_response()
        elif msg := getattr(self, "_message", None):
            await msg.delete()

    async def on_timeout(self):
        """Unused panel: remove it rather than leave dead buttons behind (unsaved changes are dropped)."""
        self.unstage()
        if self.fresh and (real := self.real) and real["status"] == "draft":
            db.run("DELETE FROM events WHERE id=? AND status='draft'", real["id"])
        inter = getattr(self, "_inter", None)
        try:
            if inter:
                await inter.delete_original_response()
            elif msg := getattr(self, "_message", None):
                await msg.delete()
        except discord.HTTPException:
            pass

    async def finish_action(self, inter, note: str, delay: float = DISMISS_INFO):
        """An action from More is done: close the panel with a short note, unless unsaved edits would be lost."""
        ch = self.changes()
        if ch and has_changes(ch):
            self.page = "main"
            return await self.show(inter, note + "\n-# Your unsaved changes are still here; press Save to keep them.",
                                   update_post=False)
        await self.close_with(inter, note, delay=delay)

    async def show(self, inter: discord.Interaction, notice: Optional[str] = None, *, update_post=True, content_too=False):
        self.notice = notice
        if inter.type == discord.InteractionType.component:
            self._inter = inter  # newest click: its token can still remove this panel when it expires
        if not self.ev:
            gone = discord.ui.LayoutView()
            gone.add_item(discord.ui.Container(discord.ui.TextDisplay("🗑️ This event was deleted.")))
            if inter.response.is_done():
                await inter.edit_original_response(view=gone)
            else:
                await inter.response.edit_message(view=gone)
            dismiss_later(inter, DISMISS_CLOSED)
            self.stop()
            return
        self.build()
        if inter.response.is_done():
            await inter.edit_original_response(view=self)
        else:
            await inter.response.edit_message(view=self)
        if update_post and self.live and not self.staged:
            await refresh(self.eid, content_too=content_too)

    def goto(self, page: str) -> Callback:
        async def cb(inter):
            self.page = page
            await self.show(inter, update_post=False)
        return cb

    def ask(self, question: str, label: str, action, *, style=discord.ButtonStyle.danger, back="main", extra=None):
        """Switch the panel to a confirmation page. `action(inter)` runs on Confirm."""
        self.confirm = dict(question=question, label=label, style=style, action=action, back=back, extra=extra)
        self.page = "confirm"

    # ---- confirmation page ----------------------------------------------
    def _page_confirm(self):
        c = self.confirm

        async def do(inter):
            self.page = c["back"]
            await c["action"](inter)

        button(self, c["label"], do, style=c["style"], row=0,
               emoji=CLOSE_EMOJI if c["label"].startswith("Close") else None)
        if c.get("extra"):
            label, action = c["extra"]

            async def do_extra(inter):
                self.page = c["back"]
                await action(inter)
            save = label == "Save"
            button(self, label, do_extra, row=0, emoji="💾" if save else None,
                   style=discord.ButtonStyle.success if save else discord.ButtonStyle.primary)
        button(self, "Go back", self.goto(c["back"]), row=0)

    # ---- main page: one card, a section per setting, each with Edit ----
    def _main_card(self) -> discord.ui.Container:
        ev = self.ev
        if ev["status"] == "tpl":
            return self._template_card()
        tz = db.tz(ev["guild_id"])
        S = lambda text, btn: discord.ui.Section(discord.ui.TextDisplay(text[:3900]), accessory=btn)  # noqa: E731
        edit = lambda cb, label="Edit", **kw: self._btn(label, cb, **kw)  # noqa: E731
        parts: list = []

        if self.notice:
            parts += [discord.ui.TextDisplay(f"> {self.notice}"[:1900])]

        series_note = ""
        if self.staged and self.base["series"] and self.base["series"]["active"]:
            series_note = ("\n-# 🔁 Part of a repeating series (More → Edit Series). On Save you choose: "
                           "this event only, this and future events, or all events in the series.")
        parts.append(S(f"## {ev['title']}\n" + (post_description(ev) or "-# No description") + series_note,
                       edit(self.edit_details)))
        parts.append(discord.ui.Separator())

        # Time
        if ev["needs_time"]:
            t = "**Time**\n⚠️ Not set yet"
        else:
            s_, e_ = ev["start_ts"], ev["end_ts"]
            t = "**Time**\n" + (f"<t:{s_}:F>" if ev["no_end"]
                                 else f"<t:{s_}:F> - <t:{e_}:{'t' if e_ - s_ < 86400 else 'F'}>")
            ser = db.series(ev["series_id"])
            repeating = ser and (ser["active"] or ev["status"] == "draft")
            extra = [repeat_sentence(ser) if repeating else "One time"]
            if repeating and ser["until_ts"]:
                extra.append(f"until <t:{ser['until_ts']}:D>")
            if repeating and (n_cancel := len(json.loads(ser["skip_ts"] or "[]"))):
                extra.append(f"{n_cancel} date{'s' if n_cancel > 1 else ''} cancelled")
            if ev["status"] in ("draft", "scheduled"):
                extra.append(f"posts <t:{ev['post_at']}:R>" if ev["post_at"] else "posts when published")
            elif repeating:
                extra.append("next repeat posts " + describe_post_rule(ser["post_ahead_min"], ser["post_after_min"])
                             .replace("the previous one", "this one"))
            t += "\n" + " · ".join(extra)
        parts.append(S(t, edit(self.edit_time)))

        parts.append(S(f"**Channel & mentions**\n<#{ev['channel_id']}> · {ev['ping'] or 'no one is pinged'}",
                       edit(self.goto("audience"))))
        who = {v: l for v, l, *_ in REMIND_TARGETS}.get(ev["remind_target"] or "signups", "everyone signed up")
        if ev["no_signup"] and (ev["remind_target"] or "signups") == "signups":
            who = "the event's mention roles" if ping_parts(ev["ping"])[0] else "@here"
        rem = f"{fmt_minutes(ev['reminder_min'])} before · {who.lower() if not who.startswith('@') else who}" if ev["reminder_min"] else "Off"
        parts.append(S(f"**Reminders**\n{rem}", edit(self.goto("schedule"))))
        parts.append(discord.ui.Separator())

        open_to = json.loads(ev["allowed_roles"])
        wl = "waitlist on" if ev["waitlist"] else "no waitlist"
        if ev["no_signup"]:
            parts.append(S("**Signups**\n📢 Off · announcement only, no buttons", edit(self.goto("audience"))))
            parts += self._look_sections(S, edit, announcement=True)
            return self._finish_card(parts)
        parts.append(S(f"**Signups**\nOn · {role_mentions(open_to) + ' only' if open_to else 'Anyone'} · "
                       f"one spot each · {wl}", edit(self.goto("audience"))))

        lines = []
        for sl in db.slots(self.eid):
            n = len(db.confirmed(self.real_sid(sl))) if self.real_sid(sl) else 0
            bits = [f"{sl['emoji'] + ' ' if sl['emoji'] else ''}{sl['name']}", f"{n}/{sl['max'] or '∞'}"]
            req = json.loads(sl["roles"])
            if req:
                bits.append(f"{role_mentions(req)} only")
            limits = load_limits(sl)
            if limits:
                bits.append("max " + ", ".join(f"{m} <@&{r}>" for r, m in limits.items()))
            lines.append(" · ".join(bits))
        parts.append(S("**Signup options**\n" + ("\n".join(lines) if lines else "-# No slots yet"),
                       edit(self.goto("slots"))))

        parts += self._look_sections(S, edit)
        return self._finish_card(parts)

    def _finish_card(self, parts) -> discord.ui.Container:
        ev = self.ev
        parts.append(discord.ui.Separator())
        status = STATUS_TEXT.get(ev["status"], ev["status"])
        if url := jump_url(self.real):
            status += f" · [Go to event]({url})"
        ch = self.changes()
        unsaved = ("✏️ **Unsaved changes.** Press **Save** to keep them" +
                   ("; the post doesn't change until then.\n" if self.live else ".\n")
                   if ch and has_changes(ch) else "")
        parts.append(discord.ui.TextDisplay(f"{unsaved}-# Event #{self.oid} · {status}"))
        return discord.ui.Container(*parts, accent_colour=ev["color"] or EMBED_COLOR)

    def _look_sections(self, S, edit, announcement=False) -> list:
        ev = self.ev
        role = f"<@&{ev['attendee_role']}>" if ev["attendee_role"] else None
        return ([] if announcement else [
            S("**Attendee role**\n" + (f"Everyone with a spot gets {role}" if role else "-# Attendees won't get a role"),
              edit(self.goto("look")))]) + [
            S(f"**Color**\n{color_label(ev['color'])}", edit(self.goto("look"))),
            S("**Image**\n" + (f"[Banner image]({ev['image_url']})" if ev["image_url"] else "-# No banner image"),
              edit(self.set_image)),
        ]

    def _bottom_row(self):
        """Buttons under the card: [Publish / Post now] [Attendees] Save · Close · More."""
        ev = self.ev
        if ev["status"] == "tpl" or self.page != "main":
            return None
        row = []
        if ev["status"] == "draft":
            if ev["needs_time"]:
                row.append(self._btn("Publish (set the time first)", self.do_publish, emoji="📤", disabled=True))
            else:
                label = "Schedule post" if ev["post_at"] and ev["post_at"] > time.time() else "Publish now"
                row.append(self._btn(label, self.do_publish, emoji="📤", style=discord.ButtonStyle.primary))
        elif ev["status"] == "scheduled":
            row.append(self._btn("Post now", self.post_now, emoji="📤", style=discord.ButtonStyle.primary))
        if ev["message_id"] and not ev["no_signup"]:
            n = sum(1 for x in db.signups(self.oid) if not x["waitlisted"])
            row.append(self._btn(f"Attendees ({n})", self.goto("members"), emoji="👥"))
        row.append(self._btn("Save", self.save_close, emoji="💾", style=discord.ButtonStyle.success))
        row.append(self._btn("Close", self.close_panel, emoji=CLOSE_EMOJI, style=discord.ButtonStyle.danger))
        row.append(self._btn("More", self.goto("more")))
        return discord.ui.ActionRow(*row[:5])

    async def dismiss(self, inter):
        """Remove the panel message."""
        if self.fresh:  # a new event that was never saved
            self.unstage()
            if (real := self.real) and real["status"] == "draft":
                await delete_event(real, inter.guild)
        self.stop()
        try:
            if not inter.response.is_done():
                await inter.response.defer()
            await inter.delete_original_response()
        except discord.HTTPException:
            pass

    async def close_panel(self, inter):
        """Close = dismiss without saving. Ask first if that would lose something."""
        ch = self.changes()
        if self.fresh:
            q = "Close without saving? This new event hasn't been saved, so it will be deleted."
        elif ch and has_changes(ch):
            q = "You have unsaved changes. Close and throw them away?"
        else:
            return await self.dismiss(inter)

        async def to_save(i):
            await self.save_close(i)
        self.ask(q, "Close without saving", self.dismiss, extra=("Save", to_save))
        await self.show(inter, update_post=False)

    async def save_close(self, inter):
        """Drafts: save and close. Posted/scheduled events: review the changes (and, for a series,
        pick which events) before they are applied."""
        ev = self.ev
        if self.staged and ev["status"] == "draft":
            commit_edit(self.eid, self.base, "this")
            self.eid, self.base, self.fresh = self.oid, None, False
            ev = self.real
            return await self.close_with(inter, f"💾 Draft **{ev['title']}** saved. It isn't posted yet; open it "
                                                f"again with `/events` (drafts are kept for 3 days).")
        if self.staged:
            ch = self.changes()
            if not has_changes(ch):
                return await self.close_with(inter, "💾 Nothing to save, no changes were made.")
            if ch["series"] and not self.scope_picked:
                self.save_scope = "future"  # repeat changes only apply to this and future events
            self.page = "save"
            return await self.show(inter, self.save_summary(ch), update_post=False)
        if self.live:
            await refresh(self.eid, content_too=True)
        await self.close_with(inter, "💾 Saved.")

    def _page_look(self):
        ev = self.ev
        rsel = discord.ui.RoleSelect(placeholder="Attendee role (none selected = no role)", min_values=0, max_values=1,
                                     row=0, default_values=[discord.Object(id=ev["attendee_role"])] if ev["attendee_role"] else [])

        async def set_role(inter):
            rid = rsel.values[0].id if rsel.values else None
            db.update_event(self.eid, attendee_role=rid)
            note = (f"✅ Everyone with a spot gets <@&{rid}>. The bot needs **Manage Roles**, and its own role must be "
                    f"above this one." if rid else "✅ Attendees won't get a role.")
            await self.show(inter, note)
        rsel.callback = set_role
        self.add_item(rsel)

        csel = discord.ui.Select(placeholder="Color", row=1, options=[
            discord.SelectOption(label=n, value=str(v), emoji=e, default=(v == (ev["color"] or 0xF1C40F)))
            for v, n, e in COLORS])

        async def set_color(inter):
            db.update_event(self.eid, color=int(csel.values[0]))
            await self.show(inter, "✅ Color updated.")
        csel.callback = set_color
        self.add_item(csel)
        button(self, "Back", self.goto("main"), emoji="⬅️", row=2)

    async def set_image(self, inter):
        async def submit(i, values):
            url = values["url"].strip()
            if url and not re.match(r"^https?://\S+$", url):
                raise UserError("Paste a full image link starting with https://")
            db.update_event(self.eid, image_url=url or None)
            await self.show(i, "✅ Banner image set." if url else "✅ Banner image removed.")
        await inter.response.send_modal(FormModal("Banner image", [dict(
            key="url", label="Image link (blank = no image)", max=500, default=self.ev["image_url"],
            placeholder="https://i.imgur.com/....png",
            hint="Right-click an image in Discord → Copy Link, or use any image URL")], submit))

    async def edit_details(self, inter):
        ev = self.ev

        async def submit(i, values):
            new = dict(title=values["title"][:200], description=values["description"] or None, info=values["info"] or None)
            changes = {k: v for k, v in new.items() if self.ev[k] != v}
            await self.review(i, changes, None)

        fields = name_fields(ev)
        if ev["status"] == "tpl":
            fields[0].update(label="Template name", max=50, placeholder="raid")
        await inter.response.send_modal(FormModal("Template" if ev["status"] == "tpl" else "Event details", fields, submit))

    async def edit_time(self, inter):
        """One form: weekday checkboxes and typed start/end/post times."""
        ev = self.ev
        tz = db.tz(ev["guild_id"])
        await inter.response.send_modal(FormModal("Time", time_fields(ev, tz), self.apply_time_values))

    async def apply_time_values(self, i, values):
        if True:
            tz = db.tz(self.ev["guild_id"])
            ev2 = self.ev
            for key, what in (("start", "Start time"), ("end", "End time")):
                v = values.get(key, "")
                if v and not re.fullmatch(r"([01]?\d|2[0-3])[:.]?[0-5]\d", v.strip()):
                    raise UserError(f"{what} `{v}` isn't a 24-hour time. Use HH:MM, for example `20:00` or `09:30`.")
            # Date: typed -> that day (repeats: the first ticked day on/after it). Blank -> new events use the
            # next matching day (today/tomorrow if no days are ticked); time edits keep the saved event date.
            values = dict(values)
            typed = (values.get("date") or "").strip()
            saved = None if ev2["needs_time"] else datetime.fromtimestamp(ev2["start_ts"], tz).date()
            new_date = parse_date(typed, tz) if typed else None
            days = values["days"]
            if ev2["needs_time"] or (new_date and new_date != saved):
                values["date"] = typed
                start, end = event_times(values, tz, days)
            else:
                values["date"] = saved.isoformat()
                start, end = event_times(values, tz, editing=True)
                if ev2["status"] == "draft" and end <= time.time():
                    raise UserError("That time has already passed.")
            no_end = 0 if values["end"] else 1
            changes = {k: v for k, v in dict(start_ts=start, end_ts=end, no_end=no_end).items()
                       if ev2[k] != v or ev2["needs_time"]}
            if ev2["needs_time"]:
                changes["needs_time"] = 0
            post_at, before, _ = parse_post(values["post"], start, tz)
            if ev2["status"] in ("draft", "scheduled") and post_at != ev2["post_at"]:
                changes["post_at"] = post_at
            ser = db.series(ev2["series_id"])
            repeating_after = bool(days) or current_repeat(ev2)[0] in ("biweekly", "monthly")
            rule = (before or (DEFAULT_REPEAT_POST_MIN if repeating_after else None), None)
            if (ser and (ser["post_ahead_min"], ser["post_after_min"]) != rule) or (not ser and any(rule) and days):
                changes["_post_ahead"] = rule
            cur = current_repeat(ev2)
            if days:
                new_rep = ("weekly", sorted(days))
            elif cur[0] in ("biweekly", "monthly"):
                new_rep = cur
            else:
                new_rep = ("once", [])
            await self.review(i, changes, new_rep if new_rep != cur else None)

    async def review(self, i, changes: dict, new_rep):
        """Apply straight away on drafts; on live events show a before → after confirmation first."""
        ev2 = self.ev
        if not changes and not new_rep:
            return await self.show(i, "Nothing changed.", update_post=False)
        if not self.live or self.staged:  # drafts and working copies: confirmed later, on Publish / Save
            return await self.apply_details(i, changes, notify=False, new_rep=new_rep)
        names = dict(title="Name", start_ts="Starts", end_ts="Ends", description="Description", info="Info", post_at="Posts at",
                     _post_ahead="Each repeat is posted")

        def show_val(k, v):
            if k == "_post_ahead":
                return describe_post_rule(*(v or (None, None)))
            if v is None:
                return "*(none)*"
            if k.endswith("_ts") or k == "post_at":
                return f"<t:{v}:F>"
            return discord.utils.escape_markdown(str(v))[:300]

        def rep_text(r):
            return "One time" if r[0] == "once" else (
                "Weekly on " + ", ".join(DAY_NAMES[d] for d in r[1]) if r[0] == "weekly" else REPEAT_LABEL[r[0]])
        def old(k):
            if k == "_post_ahead":
                ser = db.series(ev2["series_id"])
                return (ser["post_ahead_min"], ser["post_after_min"]) if ser else None
            return ev2[k]
        def shown(k, v, ev_no_end):
            return "*(no end time)*" if k == "end_ts" and ev_no_end else show_val(k, v)
        new_no_end = changes.get("no_end", ev2["no_end"])
        lines = [f"**{names[k]}:** {shown(k, old(k), ev2['no_end'])} → {shown(k, v, new_no_end)}"
                 for k, v in changes.items() if k in names and not (k == "end_ts" and ev2["no_end"] and new_no_end)]
        if "no_end" in changes and "end_ts" not in changes:
            lines.append(f"**Ends:** {shown('end_ts', ev2['end_ts'], ev2['no_end'])} → "
                         f"{shown('end_ts', ev2['end_ts'], new_no_end)}")
        if new_rep:
            lines.append(f"**Repeats:** {rep_text(current_repeat(ev2))} → {rep_text(new_rep)}")
        q = "Apply these changes to the live event?\n\n" + "\n".join(lines)
        if new_rep and new_rep[0] == "once":
            q += "\n\nThis event stays up, but no new ones will be posted."
        n = sum(1 for s in db.signups(self.eid) if not s["waitlisted"])
        extra = None
        if "start_ts" in changes and n:
            q += f"\n\n{n} {'person is' if n == 1 else 'people are'} signed up. You can notify them about the new time."
            extra = ("Apply & notify signups", lambda j: self.apply_details(j, changes, notify=True, new_rep=new_rep))
        self.ask(q, "Apply changes", lambda j: self.apply_details(j, changes, notify=False, new_rep=new_rep),
                 style=discord.ButtonStyle.success, extra=extra)
        await self.show(i, update_post=False)

    async def apply_details(self, inter, changes: dict, notify: bool, new_rep=None):
        ev = self.ev
        tz = db.tz(ev["guild_id"])
        changes = dict(changes)
        post_ahead = changes.pop("_post_ahead", ...)
        if not self.staged:  # a working copy only holds settings; Save handles these
            if "start_ts" in changes:
                changes["reminded"] = 0
            if changes.get("end_ts", ev["end_ts"]) > time.time():
                changes["ended"] = 0
            if ev["status"] == "closed" and changes.get("end_ts", ev["end_ts"]) > time.time():
                changes["status"] = "open"
        db.update_event(self.eid, **changes)
        ser = db.series(ev["series_id"])
        if ser and ser["last_event_id"] == self.eid and "start_ts" in changes:
            db.update_series(ser["id"], anchor_dom=datetime.fromtimestamp(changes["start_ts"], tz).day,
                             next_start_ts=next_occurrence(changes["start_ts"], ser["repeat"], json.loads(ser["days"]),
                                                           None, tz))
        if new_rep:
            set_repeat(self.ev, tz, repeat=new_rep[0], days=new_rep[1] if new_rep[0] == "weekly" else None)
        if post_ahead is not ... and db.series(self.ev["series_id"]):
            set_repeat(self.ev, tz, post_ahead=post_ahead[0], post_after=post_ahead[1])
        note = "✏️ Changed (not saved yet)." if self.staged else "✅ Saved."
        if new_rep:
            note += " Repeats: " + ("one time." if new_rep[0] == "once" else
                                    "every " + ", ".join(DAY_NAMES[d] for d in new_rep[1]) + "." if new_rep[0] == "weekly"
                                    else REPEAT_LABEL[new_rep[0]].lower() + ".")
        ev = self.ev
        if self.staged:
            return await self.show(inter, note)
        if ev["status"] == "scheduled" and (not ev["post_at"] or ev["post_at"] <= time.time()):
            await go_live(self.eid, inter.guild, [])
            note += " It's been posted."
        await self.show(inter, note)
        await sync_native(self.eid, inter.guild)
        if "start_ts" in changes or "title" in changes:
            await rename_thread(self.ev)
        if notify:
            await ping_signups(self.ev, f"📢 **{ev['title']}** has a new time: <t:{ev['start_ts']}:F> (<t:{ev['start_ts']}:R>).")

    async def do_publish(self, inter):
        warnings: list[str] = []
        if self.staged:  # publishing saves the draft first
            commit_edit(self.eid, self.base, "this")
            self.eid, self.base, self.fresh = self.oid, None, False
        try:
            msg = await publish(self.eid, inter.guild, warnings)
        except UserError:
            self.stage()  # keep editing on a fresh copy
            raise
        ev = self.ev
        if msg:
            note = f"✅ Posted in {msg.channel.mention}: {msg.jump_url}"
        else:
            note = f"🗓️ Scheduled. It will be posted in <#{ev['channel_id']}> <t:{ev['post_at']}:F>."
        if warnings:
            note += "\n" + "\n".join(f"⚠️ {w}" for w in warnings)
        await self.close_with(inter, note, delay=DISMISS_PUBLISHED)

    async def post_now(self, inter):
        if self.staged and has_changes(self.changes()):
            self.then_post = True
            self.page = "save"
            return await self.show(inter, self.save_summary(self.changes()), update_post=False)
        self.unstage()
        db.update_event(self.eid, post_at=None)
        msg = await go_live(self.eid, inter.guild, [])
        await self.close_with(inter, f"✅ Posted: {msg.jump_url}", delay=DISMISS_PUBLISHED)

    async def close_with(self, inter, text: str, delay: float = None):
        """Replace the panel with a short note, then remove it."""
        ev = self.ev
        done = discord.ui.LayoutView()
        done.add_item(discord.ui.Container(discord.ui.TextDisplay(text[:3900]),
                                           accent_colour=(ev["color"] if ev else None) or EMBED_COLOR))
        if inter.response.is_done():
            await inter.edit_original_response(view=done)
        else:
            await inter.response.edit_message(view=done)
        dismiss_later(inter, delay or DISMISS_CLOSED)
        self.stop()

    async def discard(self, inter):
        async def go(i):
            self.unstage()
            await delete_event(self.real, i.guild)
            await self.show(i)
        self.ask("Delete this draft? It hasn't been posted, so nobody will see it.", "Delete Draft", go, back="more")
        await self.show(inter, update_post=False)


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
