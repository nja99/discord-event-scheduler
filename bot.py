#!/usr/bin/env python3
"""
Event Signup Bot
================
Start the bot with:  python bot.py

Members                          Managers (Manage Events / Admin / roles you pick)
-------                          -----------------------------------------------
* click a slot to join / leave   * /event-create  -> name -> setup panel -> Publish
* full slot -> waitlist, DM      * ⚙️ Manage on every post (changes apply on Save)
  when a spot opens              * /events, /event-scheduled
* /my-events                     * /event-settings (roles, timezone, templates, history, exports)

The code lives in the eventbot/ folder, one file per part (see README.md).
"""
from __future__ import annotations

from eventbot.commands import *  # noqa: F401,F403  (loads every part and registers the slash commands)


# =========================================================================== #
# Background loop: scheduled posts, recurring series, reminders, auto-close
# =========================================================================== #
@tasks.loop(seconds=30)
async def ticker():
    capture_started_rosters(db.c)
    now = int(time.time())
    # forget drafts nobody published within 3 days
    db.run("DELETE FROM events WHERE status='draft' AND created_at < ?", now - 3 * 86400)
    db.run("DELETE FROM events WHERE status='tpl' AND created_at < ?", now - 86400)
    drop_stale_edits(now - 3600)  # unsaved working copies of panels that were never closed

    for ev in db.all("SELECT * FROM events WHERE status='scheduled' AND post_at <= ?", now):
        try:
            guild = bot.get_guild(ev["guild_id"])
            if guild:
                await go_live(ev["id"], guild, [])
        except Exception:
            log.exception("Couldn't post scheduled event %s", ev["id"])

    for ser in db.all("SELECT * FROM series WHERE active=1 AND shadow=0"):
        try:
            await run_series(ser)
        except Exception:
            log.exception("Series %s failed", ser["id"])

    for ev in db.all("SELECT * FROM events WHERE status='open'"):
        try:
            if ev["end_ts"] <= now and not ev["ended"]:
                # Signups stay open; only the attendee role is taken back once the event is over.
                db.update_event(ev["id"], ended=1)
                await sync_roles(ev["id"])
                continue
            if ev["reminder_min"] and not ev["reminded"] and now >= ev["start_ts"] - ev["reminder_min"] * 60:
                db.update_event(ev["id"], reminded=1)
                if now <= ev["start_ts"] + 60:
                    await send_reminder(ev)
        except Exception:
            log.exception("Ticker failed for event %s", ev["id"])

    await cleanup_event_posts()


bot.background_tasks.append(ticker)


@ticker.before_loop
async def _wait_ready():
    await bot.wait_until_ready()


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Set DISCORD_TOKEN in your environment or a .env file.")
    bot.run(TOKEN)
