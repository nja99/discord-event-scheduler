"""Things that talk to Discord: posting, refreshing, reminders, threads, repeats, cleanup."""
from __future__ import annotations

from .buttons import *  # noqa: F401,F403

# =========================================================================== #
# Actions that talk to Discord
# =========================================================================== #






async def get_channel(cid: int):
    return bot.get_channel(cid) or await bot.fetch_channel(cid)


async def refresh(event_id: int, *, content_too=False):
    """Re-draw the public post (no-op for drafts / unposted events) and keep attendee roles in step."""
    ev = db.event(event_id)
    if not ev or not ev["message_id"]:
        return
    await sync_roles(event_id)
    try:
        ch = await get_channel(ev["channel_id"])
        kw = dict(embed=render_embed(event_id), view=public_view(event_id))
        if content_too:
            kw["content"] = ev["ping"]
        await ch.get_partial_message(ev["message_id"]).edit(**kw)
    except discord.NotFound:
        log.warning("Post for event %s is gone (repost it from the panel)", event_id)
    except discord.HTTPException as e:
        log.warning("Couldn't refresh event %s: %s", event_id, e)


_role_warned: set[int] = set()


async def sync_roles(event_id: int, *, clear=False):
    """Give the attendee role to everyone with a spot and take it from everyone else (tracked per event).
    Roles are removed again when the event ends or is deleted."""
    ev = db.event(event_id)
    if not ev:
        return
    guild = bot.get_guild(ev["guild_id"])
    if not guild:
        return
    role_id = ev["attendee_role"]
    live = ev["status"] in ("open", "cancelled") and not clear and not ev["ended"]
    want = {s["user_id"] for s in db.signups(event_id) if not s["waitlisted"]} if role_id and live else set()
    grants = {g["user_id"]: g["role_id"] for g in db.all("SELECT * FROM role_grants WHERE event_id=?", event_id)}
    todo = [(uid, rid, False) for uid, rid in grants.items() if uid not in want or rid != role_id]
    todo += [(uid, role_id, True) for uid in want if grants.get(uid) != role_id]
    for uid, rid, add in todo:
        role = guild.get_role(rid)
        try:
            member = guild.get_member(uid) or await guild.fetch_member(uid)
            if role and member:
                await (member.add_roles if add else member.remove_roles)(role, reason=f"Event #{event_id} attendee")
            if add:
                db.run("INSERT OR REPLACE INTO role_grants (event_id, user_id, role_id) VALUES (?,?,?)", event_id, uid, rid)
            else:
                db.run("DELETE FROM role_grants WHERE event_id=? AND user_id=?", event_id, uid)
        except discord.NotFound:
            db.run("DELETE FROM role_grants WHERE event_id=? AND user_id=?", event_id, uid)
        except discord.HTTPException as e:
            if event_id not in _role_warned:
                _role_warned.add(event_id)
                log.warning("Can't manage the attendee role for event %s (%s). The bot needs Manage Roles and its "
                            "own role must be above the attendee role.", event_id, e)
            return


async def notify_promoted(event_id: int, promoted: list[tuple[int, str]]):
    ev = db.event(event_id)
    for uid, slot_name in promoted:
        try:
            user = bot.get_user(uid) or await bot.fetch_user(uid)
            link = jump_url(ev)
            await user.send(f"🎉 A spot opened up! You've been moved from the waitlist into **{slot_name}** "
                            f"for **{ev['title']}** (<t:{ev['start_ts']}:F>)." + (f"\n{link}" if link else ""))
        except discord.HTTPException:
            pass  # DMs closed


async def post_event(event_id: int, channel) -> discord.Message:
    ev = db.event(event_id)
    try:
        msg = await channel.send(
            content=ev["ping"], embed=render_embed(event_id), view=public_view(event_id),
            allowed_mentions=discord.AllowedMentions(everyone=True, roles=True, users=False),
        )
    except discord.Forbidden:
        raise UserError(f"I can't post in {channel.mention}. I need View Channel, Send Messages and Embed Links there.")
    except discord.HTTPException as e:
        raise UserError(f"Discord rejected the post (often a bad slot emoji): {e.text or e}")
    db.update_event(event_id, message_id=msg.id, channel_id=msg.channel.id)
    return msg


async def delete_thread(ev, reason: str = "Event post removed") -> bool:
    """Delete the event's reminder thread (Discord keeps a thread when its post is deleted). True when it's gone."""
    if not ev["thread_id"]:
        return True
    try:
        thread = await get_channel(ev["thread_id"])
        if not isinstance(thread, discord.Thread) or thread.guild.id != ev["guild_id"]:
            log.error("Event #%s has an invalid linked thread; not deleting it", ev["id"])
            return False
        await thread.delete(reason=f"Event #{ev['id']}: {reason}")
    except discord.NotFound:
        pass
    except discord.HTTPException as exc:
        log.warning("Couldn't delete event #%s thread (the bot needs Manage Threads): %s", ev["id"], exc)
        return False
    db.update_event(ev["id"], thread_id=None)
    return True


async def delete_post(ev, *, require_success=False):
    """Remove the event post and its thread (Delete Event, Repost, moving to another channel)."""
    await delete_thread(ev)
    if ev["message_id"]:
        try:
            ch = await get_channel(ev["channel_id"])
            await ch.get_partial_message(ev["message_id"]).delete()
        except discord.NotFound:
            pass
        except discord.HTTPException:
            if require_success:
                return False  # keep the message ID so timed cleanup can retry
        db.update_event(ev["id"], message_id=None, thread_id=None)  # a repost gets a fresh thread
    return True


async def go_live(event_id: int, guild: discord.Guild, warnings: list[str]) -> discord.Message:
    prev = db.event(event_id)["status"]
    db.update_event(event_id, status="open")
    ev = db.event(event_id)
    try:
        msg = await post_event(event_id, await get_channel(ev["channel_id"]))
    except (UserError, discord.HTTPException):
        db.update_event(event_id, status=prev)
        raise
    if ev["native"] and not ev["discord_event_id"] and ev["start_ts"] > time.time():
        try:
            se = await guild.create_scheduled_event(
                name=ev["title"][:100],
                description=((ev["description"] or "")[:900] + f"\nSign up: {msg.jump_url}").strip(),
                start_time=datetime.fromtimestamp(ev["start_ts"]).astimezone(),
                end_time=datetime.fromtimestamp(ev["end_ts"]).astimezone(),
                entity_type=discord.EntityType.external,
                privacy_level=discord.PrivacyLevel.guild_only,
                location=f"#{getattr(msg.channel, 'name', 'events')}"[:100],
            )
            db.update_event(event_id, discord_event_id=se.id)
        except discord.HTTPException as e:
            warnings.append(f"Couldn't create the Discord calendar event (I need Manage Events): {e.text or e}")
    return msg


async def publish(event_id: int, guild: discord.Guild, warnings: list[str]) -> Optional[discord.Message]:
    """Draft -> scheduled (post later) or open (post now)."""
    ev = db.event(event_id)
    if ev["needs_time"]:
        raise UserError("Set the date and time first with 🕒 Time.")
    if not db.slots(event_id) and not ev["no_signup"]:
        db.update_event(event_id, no_signup=1)  # nothing to sign up for: post it as an announcement
        warnings.append("It has no slots, so it was posted as an announcement (no signup buttons).")
        ev = db.event(event_id)
    if ev["end_ts"] <= time.time():
        raise UserError("This event would already be over. Change the time in Details first.")
    if ser := db.series(ev["series_id"]):
        db.update_series(ser["id"], active=1, last_event_id=event_id)
    if ev["post_at"] and ev["post_at"] > time.time():
        db.update_event(event_id, status="scheduled")
        return None
    return await go_live(event_id, guild, warnings)


async def sync_native(event_id: int, guild: discord.Guild):
    ev = db.event(event_id)
    if not ev or not ev["discord_event_id"]:
        return
    try:
        se = guild.get_scheduled_event(ev["discord_event_id"]) or await guild.fetch_scheduled_event(ev["discord_event_id"])
        if ev["status"] == "cancelled":
            await se.cancel()
        elif ev["start_ts"] > time.time():
            await se.edit(name=ev["title"][:100],
                          start_time=datetime.fromtimestamp(ev["start_ts"]).astimezone(),
                          end_time=datetime.fromtimestamp(ev["end_ts"]).astimezone())
    except discord.HTTPException as e:
        log.warning("Couldn't sync Discord calendar event for #%s: %s", event_id, e)


async def delete_event(ev, guild):
    await sync_roles(ev["id"], clear=True)
    db.run("DELETE FROM role_grants WHERE event_id=?", ev["id"])
    await delete_post(ev)
    if ev["discord_event_id"]:
        try:
            se = await guild.fetch_scheduled_event(ev["discord_event_id"])
            await se.delete()
        except discord.HTTPException:
            pass
    if ev["status"] == "draft" and ev["series_id"]:
        db.run("DELETE FROM series WHERE id=? AND active=0", ev["series_id"])
    db.run("DELETE FROM events WHERE id=?", ev["id"])


def thread_name(ev) -> str:
    when = datetime.fromtimestamp(ev["start_ts"], db.tz(ev["guild_id"])).strftime("%a %d %b %H:%M")
    return f"{ev['title'][:80]} · {when}"[:100]


async def notice_target(ev):
    """The event's reminder thread (created under the post on first use). Falls back to the channel."""
    ch = await get_channel(ev["channel_id"])
    if not ev["message_id"]:
        return ch, False
    if ev["thread_id"]:
        try:
            th = bot.get_channel(ev["thread_id"]) or await bot.fetch_channel(ev["thread_id"])
            if th.archived and not th.locked:
                await th.edit(archived=False)
            return th, True
        except discord.HTTPException:
            db.update_event(ev["id"], thread_id=None)  # deleted: make a new one
    try:
        msg = await ch.fetch_message(ev["message_id"])
        th = msg.thread or await msg.create_thread(name=thread_name(ev), auto_archive_duration=1440)
        db.update_event(ev["id"], thread_id=th.id)
        return th, True
    except discord.HTTPException as e:
        log.warning("Couldn't open a thread for event %s (%s); pinging in the channel", ev["id"], e)
        return ch, False


async def rename_thread(ev):
    if ev["thread_id"]:
        try:
            th = bot.get_channel(ev["thread_id"]) or await bot.fetch_channel(ev["thread_id"])
            await th.edit(name=thread_name(ev))
        except discord.HTTPException:
            pass


async def send_reminder(ev):
    header = f"⏰ **{ev['title']}** starts <t:{ev['start_ts']}:R>!"
    target = ev["remind_target"] or "signups"
    if target == "signups" and ev["no_signup"]:
        target = "roles" if ping_parts(ev["ping"])[0] else "here"  # nobody signs up to an announcement
    if target == "signups":
        return await ping_signups(ev, header)
    roles, _ = ping_parts(ev["ping"])
    mention = {"everyone": "@everyone", "here": "@here", "roles": role_mentions(roles)}.get(target)
    if not mention:  # "roles" chosen but no ping roles set
        return await ping_signups(ev, header)
    ch = await get_channel(ev["channel_id"])
    link = jump_url(ev)
    await ch.send(f"{mention} {header}" + (f"\n{link}" if link else ""),
                  allowed_mentions=discord.AllowedMentions(everyone=target in ("everyone", "here"), roles=True))
    return -1


async def ping_signups(ev, header: str):
    users = [f"<@{s['user_id']}>" for s in db.signups(ev["id"]) if not s["waitlisted"]]
    if not users:
        return 0
    ch, in_thread = await notice_target(ev)
    link = None if in_thread else jump_url(ev)
    head = header + (f" ({link})" if link else "") + "\n"
    for chunk in chunk_lines([" ".join(users[i:i + 40]) for i in range(0, len(users), 40)], 1900 - len(head)):
        await ch.send(head + chunk, allowed_mentions=discord.AllowedMentions(users=True))
        head = ""
    return len(users)


def clone_event(src_id: int, start_ts: int, setup: Optional[dict] = None) -> int:
    """The next repeat. It copies the series' saved setup when there is one, otherwise the latest occurrence."""
    src = db.event(src_id)
    if setup:
        src = {**dict(src), **setup["fields"]}
        src["end_ts"] = src["start_ts"] + setup["duration"]
    eid = db.run(
        """INSERT INTO events (guild_id, channel_id, creator_id, title, description, start_ts, end_ts, ping,
           allowed_roles, reminder_min, series_id, native, waitlist, status, created_at, creator_name, remind_target,
           no_end, color, image_url, attendee_role, info)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'open',?,?,?,?,?,?,?,?)""",
        src["guild_id"], src["channel_id"], src["creator_id"], src["title"], src["description"],
        start_ts, start_ts + (src["end_ts"] - src["start_ts"]), src["ping"], src["allowed_roles"],
        src["reminder_min"], src["series_id"], src["native"], src["waitlist"], int(time.time()), src["creator_name"],
        src["remind_target"], src["no_end"], src["color"], src["image_url"], src["attendee_role"], src["info"],
    )
    db.update_event(eid, no_signup=src["no_signup"])
    for s in (setup["slots"] if setup else db.slots(src_id)):
        db.add_slot(eid, s["name"], s["emoji"], s["max"], json.loads(s["roles"]), load_limits(s))
    return eid


def clone_draft_event(src_id: int, guild_id: int, user_id: int, creator_name: str, title: str) -> int:
    """Copy an event to an independent draft, atomically, without attendees or Discord IDs."""
    src = db.event(src_id)
    if not src or src["guild_id"] != guild_id or src["status"] == "tpl":
        raise UserError("This event is no longer available in this server.")
    allowed = db.event_channels(guild_id)
    if allowed and src["channel_id"] not in allowed:
        raise UserError("The source channel is no longer an allowed event channel. Change its channel first.")
    title = title.strip()
    if not title:
        raise UserError("Enter a name for the cloned event.")
    tz = db.tz(guild_id)
    ser = db.series(src["series_id"])
    repeating = bool(ser and (ser["active"] or src["status"] == "draft"))
    start, end = src["start_ts"], src["end_ts"]
    if not src["needs_time"] and start <= time.time():
        if repeating and ser["repeat"] in ("biweekly", "monthly"):
            while start <= time.time():
                start = next_occurrence(start, ser["repeat"], json.loads(ser["days"]), ser["anchor_dom"], tz)
            end = start + (src["end_ts"] - src["start_ts"])
        else:
            sd, ed = datetime.fromtimestamp(start, tz), datetime.fromtimestamp(end, tz)
            days = current_repeat(src)[1] if repeating else []
            start, end = event_times(dict(start=sd.strftime("%H:%M"),
                                         end="" if src["no_end"] else ed.strftime("%H:%M")), tz, days)
    ahead = ser["post_ahead_min"] if repeating else None
    if ahead is None and src["post_at"] and not src["needs_time"]:
        ahead = max(0, (src["start_ts"] - src["post_at"]) // 60)
    post_at = start - ahead * 60 if ahead is not None and not src["needs_time"] else None
    copied = {key: src[key] for key in (
        "guild_id", "channel_id", "description", "ping", "allowed_roles", "reminder_min", "native",
        "waitlist", "remind_target", "no_end", "color", "image_url", "attendee_role", "info", "no_signup",
        "needs_time",
    )}
    copied.update(title=title[:200], creator_id=user_id, creator_name=creator_name[:80], status="draft",
                  created_at=int(time.time()), start_ts=start, end_ts=end, post_at=post_at)
    # DB.run commits per call, so use the connection directly for this all-or-nothing copy.
    with db.c:
        with without_audit():
            columns = ", ".join(copied)
            placeholders = ", ".join("?" for _ in copied)
            eid = db.c.execute(f"INSERT INTO events ({columns}) VALUES ({placeholders})", tuple(copied.values())).lastrowid
            for slot in db.slots(src_id):
                db.c.execute("""INSERT INTO slots (event_id, position, name, emoji, max, roles, role_limits)
                              VALUES (?,?,?,?,?,?,?)""",
                             (eid, slot["position"], slot["name"], slot["emoji"], slot["max"], slot["roles"], slot["role_limits"]))
            if repeating:
                # A cloned recurrence has its own schedule. Old cancelled dates and stop dates are not copied.
                anchor = ser["anchor_dom"] or datetime.fromtimestamp(start, tz).day
                sid = db.c.execute("""INSERT INTO series (guild_id, repeat, days, anchor_dom, post_ahead_min,
                    post_after_min, next_start_ts, last_event_id, active) VALUES (?,?,?,?,?,?,?,?,0)""",
                    (guild_id, ser["repeat"], ser["days"], anchor,
                     ser["post_ahead_min"], ser["post_after_min"],
                     next_occurrence(start, ser["repeat"], json.loads(ser["days"]), anchor, tz), eid)).lastrowid
                db.c.execute("UPDATE events SET series_id=? WHERE id=?", (sid, eid))
        record_audit(db.c, src, "Event cloned", {"new_event_id": eid, "title": title[:200]})
        record_audit(db.c, db.event(eid), "Draft cloned", {"source_event_id": src_id, "title": title[:200],
                     "slots_copied": len(db.slots(eid)), "attendees_copied": 0, "independent_schedule": repeating})
    return eid


async def cleanup_event_posts():
    """Delete due event posts, threads and native events, retaining IDs until each deletion succeeds."""
    now = int(time.time())
    rows = db.all("""SELECT e.* FROM events e JOIN guild_settings g ON g.guild_id=e.guild_id
                     WHERE (e.message_id IS NOT NULL OR e.thread_id IS NOT NULL OR e.discord_event_id IS NOT NULL)
                     AND g.auto_delete_enabled=1 AND e.status IN ('open','closed','cancelled') AND e.needs_time=0
                     AND CASE WHEN e.no_end=1 THEN e.start_ts + g.no_end_delete_after_min * 60
                              ELSE e.end_ts + g.delete_after_min * 60 END <= ?""", now)
    for ev in rows:
        try:
            async with lock_for(ev["id"]):
                current = db.event(ev["id"])
                if not current:
                    continue
                settings = db.cleanup_settings(current["guild_id"])
                due_at = cleanup_deadline(current, settings)
                if due_at is None or due_at > int(time.time()):
                    continue
                if current["thread_id"]:
                    try:
                        thread = await get_channel(current["thread_id"])
                        if not isinstance(thread, discord.Thread) or thread.guild.id != current["guild_id"]:
                            log.error("Event #%s has an invalid linked thread; skipping cleanup", current["id"])
                            continue
                        await thread.delete(reason=f"Event #{current['id']} timed cleanup")
                    except discord.NotFound:
                        pass
                    except discord.HTTPException as exc:
                        log.warning("Couldn't delete event #%s thread (Manage Threads required); will retry: %s", current["id"], exc)
                        continue
                    db.update_event(current["id"], thread_id=None)
                if current["discord_event_id"]:
                    guild = bot.get_guild(current["guild_id"])
                    if not guild:
                        continue
                    try:
                        native = guild.get_scheduled_event(current["discord_event_id"]) or await guild.fetch_scheduled_event(current["discord_event_id"])
                        await native.delete()
                    except discord.NotFound:
                        pass
                    except discord.HTTPException as exc:
                        log.warning("Couldn't delete event #%s calendar event; will retry: %s", current["id"], exc)
                        continue
                    db.update_event(current["id"], discord_event_id=None)
                if not await delete_post(db.event(current["id"]), require_success=True):
                    continue
                if current["status"] == "open":
                    db.update_event(current["id"], status="closed", ended=1)
                with db.c:
                    record_audit(db.c, current, "Event and thread automatically deleted",
                                 {"cleanup_at": due_at, "auto_delete_basis": "start" if current["no_end"] else "end",
                                  "message_id": current["message_id"],
                                  "thread_id": current["thread_id"], "discord_event_id": current["discord_event_id"]})
                await sync_roles(current["id"], clear=True)
        except Exception:
            log.exception("Couldn't auto-delete event #%s and its thread", ev["id"])


def upcoming_dates(ser, tz, n=10) -> list[int]:
    """The next n start times of a series, including ones that were cancelled."""
    out, ts = [], ser["next_start_ts"]
    days = json.loads(ser["days"])
    for _ in range(n):
        if ser["until_ts"] and ts > ser["until_ts"]:
            break
        out.append(ts)
        ts = next_occurrence(ts, ser["repeat"], days, ser["anchor_dom"], tz)
    return out


def skip_past_cancelled(ser, tz):
    """Move the series' next date past any cancelled dates. Returns the updated row."""
    skips = set(json.loads(ser["skip_ts"] or "[]"))
    if not skips:
        return ser
    nxt, days, changed = ser["next_start_ts"], json.loads(ser["days"]), False
    while nxt in skips:
        skips.discard(nxt)
        nxt = next_occurrence(nxt, ser["repeat"], days, ser["anchor_dom"], tz)
        changed = True
    skips = {x for x in skips if x > time.time()}
    db.update_series(ser["id"], next_start_ts=nxt, skip_ts=json.dumps(sorted(skips)))
    return db.series(ser["id"]) if changed or True else ser


async def run_series(ser):
    now = int(time.time())
    guild = bot.get_guild(ser["guild_id"])
    if not guild:
        return
    tz = db.tz(guild.id)
    days = json.loads(ser["days"])
    latest = db.event(ser["last_event_id"]) if ser["last_event_id"] else None
    if not latest or latest["status"] == "draft":
        latest = db.one("SELECT * FROM events WHERE series_id=? AND status NOT IN ('draft','tpl','edit') ORDER BY start_ts DESC LIMIT 1", ser["id"])
    if not latest:
        db.update_series(ser["id"], active=0)
        return
    if latest["status"] == "scheduled":
        return  # the current one isn't even posted yet
    ser = skip_past_cancelled(ser, tz)
    nxt = ser["next_start_ts"]
    if ser["post_ahead_min"]:
        due = now >= nxt - ser["post_ahead_min"] * 60
    elif ser["post_after_min"]:
        due = now >= latest["end_ts"] + ser["post_after_min"] * 60 or latest["status"] == "cancelled"
    else:
        due = now >= latest["end_ts"] or latest["status"] == "cancelled"
    if not due:
        return
    skips = set(json.loads(ser["skip_ts"] or "[]"))
    while nxt <= now or nxt in skips:
        nxt = next_occurrence(nxt, ser["repeat"], days, ser["anchor_dom"], tz)
    if ser["until_ts"] and nxt > ser["until_ts"]:
        db.update_series(ser["id"], active=0)
        await refresh(latest["id"])
        return
    eid = clone_event(latest["id"], nxt, json.loads(ser["setup"]) if ser["setup"] else None)
    db.update_series(ser["id"], last_event_id=eid,
                     next_start_ts=next_occurrence(nxt, ser["repeat"], days, ser["anchor_dom"], tz))
    warnings: list[str] = []
    try:
        await go_live(eid, guild, warnings)
    except (UserError, discord.HTTPException) as e:
        log.warning("Series %s couldn't post: %s", ser["id"], e)
        db.run("DELETE FROM events WHERE id=?", eid)
        db.update_series(ser["id"], last_event_id=latest["id"], next_start_ts=ser["next_start_ts"])


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
