"""Manager panel: reviewing and saving a live event's changes (this / future / all events)."""
from __future__ import annotations

from .panel_setup import *  # noqa: F401,F403


class SavePages:
    """Save page: summary of unsaved changes, scope picker, applying them to Discord."""

    # ---- saving a live event's changes ------------------------------------
    def save_summary(self, ch: dict) -> str:
        b, cp = self.base["event"], db.event(self.eid)
        tz = db.tz(b["guild_id"])
        onoff = lambda v: "On" if v else "Off"  # noqa: E731
        fmt = {
            "title": ("Name", lambda v: discord.utils.escape_markdown(v or "")[:200]),
            "description": ("Description", lambda v: "*(none)*" if not v else discord.utils.escape_markdown(v)[:150]),
            "info": ("Info lines", lambda v: "*(none)*" if not v else discord.utils.escape_markdown(v)[:150]),
            "start_ts": ("Starts", lambda v: f"<t:{v}:F>"),
            "post_at": ("Posts at", lambda v: f"<t:{v}:F>" if v else "when published"),
            "channel_id": ("Channel", lambda v: f"<#{v}>"),
            "ping": ("Mentions", lambda v: v or "nobody"),
            "allowed_roles": ("Who can sign up", lambda v: role_mentions(json.loads(v)) or "everyone"),
            "reminder_min": ("Reminder", lambda v: f"{fmt_minutes(v)} before" if v else "off"),
            "remind_target": ("Reminder pings", lambda v: dict((x, l) for x, l, *_ in REMIND_TARGETS).get(v or "signups", v)),
            "native": ("Discord calendar", onoff),
            "waitlist": ("Waitlist", onoff),
            "no_signup": ("Signups", lambda v: onoff(not v)),
            "color": ("Color", color_label),
            "image_url": ("Banner image", lambda v: "set" if v else "none"),
            "attendee_role": ("Attendee role", lambda v: f"<@&{v}>" if v else "none"),
        }
        lines = []
        f = ch["fields"]
        for k, v in f.items():
            if k in fmt:
                name, show = fmt[k]
                lines.append(f"**{name}:** {show(b[k])} → {show(v)}")
        if "end_ts" in f or "no_end" in f:
            end = lambda ev: "no end time" if ev["no_end"] else f"<t:{ev['end_ts']}:F>"  # noqa: E731
            if end(b) != end(cp):
                lines.append(f"**Ends:** {end(b)} → {end(cp)}")
        if "channel_id" in f and b["message_id"]:
            lines.append("-# The post moves to the new channel (its old thread is removed); signups are kept.")
        for src, diff in ch["slot_updates"].items():
            old = next(s for s in self.base["slots"] if s["id"] == src)
            what = []
            if "name" in diff:
                what.append(f"renamed to **{diff['name']}**")
            if "emoji" in diff:
                what.append(f"emoji {diff['emoji'] or 'removed'}")
            if "max" in diff:
                what.append(f"max {old['max'] or '∞'} → {diff['max'] or '∞'}")
            if "roles" in diff:
                what.append("open to " + (role_mentions(json.loads(diff["roles"])) or "everyone"))
            if "role_limits" in diff:
                what.append("role caps changed")
            lines.append(f"**Slot {old['name']}:** " + ", ".join(what))
        for s in ch["slot_added"]:
            lines.append(f"**New slot:** {(s['emoji'] or '') + ' ' if s['emoji'] else ''}{s['name']} (max {s['max'] or '∞'})")
        for s in ch["slot_removed"]:
            n = len(db.confirmed(s["id"])) + len(db.waitlist(s["id"]))
            lines.append(f"**Removed slot:** {s['name']}" + (f" · ⚠️ {n} signup{'s' if n != 1 else ''} lost" if n else ""))
        if ch["reordered"] and not ch["slot_added"]:
            lines.append("**Slots:** new order")
        sr, bser = ch["series"], self.base["series"]
        if sr:
            cur = db.series(cp["series_id"])
            was = repeat_sentence(bser) if bser and bser["active"] else "One time"
            now_ = repeat_sentence(cur) if cur and cur["active"] else "One time"
            if was != now_:
                lines.append(f"**Repeats:** {was} → {now_}")
            if "until_ts" in sr:
                u = lambda v: f"<t:{v}:D>" if v else "forever"  # noqa: E731
                lines.append(f"**Repeat until:** {u(bser['until_ts'] if bser else None)} → {u(sr['until_ts'])}")
            if "post_ahead_min" in sr or "post_after_min" in sr:
                old_rule = (bser["post_ahead_min"], bser["post_after_min"]) if bser else (None, None)
                lines.append(f"**Each repeat is posted:** {describe_post_rule(*old_rule)} → "
                             f"{describe_post_rule(cur['post_ahead_min'], cur['post_after_min'])}")
        text = "\n".join(lines) or "Small changes."
        if self.base["series"] and self.base["series"]["active"]:
            text += "\n\n**Apply to:** " + SCOPES[self.save_scope]
            others = self.other_occurrences()
            if self.save_scope != "this" and others:
                text += f" · also updates {len(others)} other upcoming event{'s' if len(others) > 1 else ''}"
            if self.save_scope == "this":
                text += "\n-# Future repeats keep their current setup."
                if sr:
                    text += "\n⚠️ Edit Series changes are only saved with *This and future events* or *All events*."
            else:
                text += "\n-# Future repeats use the new setup."
        return text[:3800]

    def other_occurrences(self) -> list:
        ser = self.base["series"] if self.staged else None
        if not ser:
            return []
        rows = db.all("SELECT * FROM events WHERE series_id=? AND id!=? AND status IN ('open','scheduled') AND end_ts > ?",
                      ser["id"], self.oid, int(time.time()))
        if self.save_scope == "future":
            rows = [r for r in rows if r["start_ts"] > self.base["event"]["start_ts"]]
        return rows

    def _page_save(self):
        if self.base["series"] and self.base["series"]["active"]:
            sel = discord.ui.Select(placeholder="Apply the changes to…", row=0, options=[
                discord.SelectOption(label=SCOPES["this"], value="this", emoji="1️⃣", default=self.save_scope == "this",
                                     description="Only this date. Future repeats keep the old setup"),
                discord.SelectOption(label=SCOPES["future"], value="future", emoji="⏩",
                                     default=self.save_scope == "future",
                                     description="This date, later posted dates and new repeats"),
                discord.SelectOption(label=SCOPES["all"], value="all", emoji="🔁", default=self.save_scope == "all",
                                     description="Every upcoming date in the series and new repeats")])

            async def pick(inter):
                self.save_scope = sel.values[0]
                self.scope_picked = True
                await self.show(inter, self.save_summary(self.changes()), update_post=False)
            sel.callback = pick
            self.add_item(sel)
        ch = self.changes()
        label = "Save & post now" if self.then_post else "Save"
        button(self, label, lambda i: self.do_save(i, notify=False), emoji="💾", style=discord.ButtonStyle.success, row=1)
        signed = sum(1 for x in db.signups(self.oid) if not x["waitlisted"])
        if signed and ("start_ts" in ch["fields"] or "end_ts" in ch["fields"]):
            button(self, "Save & notify signups", lambda i: self.do_save(i, notify=True), emoji="📢",
                   style=discord.ButtonStyle.primary, row=1)

        async def back(inter):
            self.then_post = False
            self.page = "main"
            await self.show(inter, update_post=False)
        button(self, "Go back", back, emoji="⬅️", row=1)

    async def do_save(self, inter, notify: bool):
        res = commit_edit(self.eid, self.base, self.save_scope)
        self.eid, self.base = self.oid, None
        guild = inter.guild
        warnings: list[str] = []
        for eid in res["events"]:
            ev = db.event(eid)
            if not ev:
                continue
            try:
                promoted = promote_all(eid)
                if eid in res["moved"] and ev["message_id"]:
                    await delete_post({**dict(ev), "channel_id": res["moved"][eid]})
                    await post_event(eid, await get_channel(ev["channel_id"]))
                else:
                    await refresh(eid, content_too=True)
                await sync_native(eid, guild)
                if eid in res["renamed"]:
                    await rename_thread(db.event(eid))
                await notify_promoted(eid, promoted)
                if notify and eid in res["retimed"]:
                    e2 = db.event(eid)
                    await ping_signups(e2, f"📢 **{e2['title']}** has a new time: <t:{e2['start_ts']}:F> "
                                           f"(<t:{e2['start_ts']}:R>).")
            except (UserError, discord.HTTPException) as e:
                warnings.append(f"Event #{eid}: {e}")
        ev = db.event(self.oid)
        posted = None
        if ev["status"] == "scheduled" and (self.then_post or not ev["post_at"] or ev["post_at"] <= time.time()):
            if self.then_post:
                db.update_event(self.oid, post_at=None)
            try:
                posted = await go_live(self.oid, guild, warnings)
            except UserError as e:
                warnings.append(str(e))
        ev = db.event(self.oid)
        n_other = len(res["events"]) - 1
        text = "💾 Saved"
        if n_other:
            text += f" to this event and {n_other} other upcoming event{'s' if n_other > 1 else ''}"
        elif res["scope"] == "this" and active_series(ev):
            text += " for this event only"
        text += "."
        if res["scope"] != "this" and active_series(ev):
            text += " New repeats use the new setup."
        if posted:
            text += f" Posted: {posted.jump_url}"
        elif ev["status"] == "scheduled":
            text += f" It will be posted <t:{ev['post_at']}:F>."
        elif url := jump_url(ev):
            text += f" {url}"
        if warnings:
            text += "\n" + "\n".join(f"⚠️ {w}" for w in warnings[:5])
        await self.close_with(inter, text, delay=DISMISS_PUBLISHED if posted else DISMISS_CLOSED + 3)


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
