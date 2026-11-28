# Event Signup Bot

A Discord bot for event signups: role-locked slots, a fair waitlist, one-time or repeating events, reminders and history. Everything is managed with buttons, dropdowns and forms inside Discord; there's nothing to configure in code.

**Setting it up?** Follow [SETUP.md](SETUP.md): create the bot, install, configure, run and keep it running.

## Features

- **One-click signups.** Members click a slot's icon on the event post to join, and click again to leave. One spot per person.
- **Slots** each have an emoji and a limit, plus optional **role locks** (only certain roles can pick it) and **role caps** (at most N people with a role).
- **Waitlist.** A full slot puts people in a queue. They move up automatically, first come first served, and get a DM.
- **One-time or repeating events.** Repeats can be weekly on chosen days, every 2 weeks or monthly. Each date is its own post with its own signups, posted a set time before it starts.
- **Reminders** go in a thread under the post. They ping signups, the event's roles, @here or @everyone.
- **Timezones.** Set once per server; everyone sees times in their own timezone.
- **Nothing changes until you press Save.** Every panel has 💾 **Save** and ✖️ **Close**. For a repeating event, Save asks whether changes apply to this event only, this and future events, or the whole series.
- **Also included:** announcements (posts without signup buttons), templates, an attendee role, Discord calendar entries, auto-delete of old posts, a change history, and CSV exports of who was signed up.

## Commands

Every command except `/my-events` is for **managers**: the server owner, anyone with Administrator, Manage Server or Manage Events, and any role added in `/event-settings`. Members sign up with the buttons on the post.

| Command | What it does |
|---|---|
| `/event-create [template]` | Name a new event, then set it up in a panel. It posts in the channel you run it in |
| `/events` | Upcoming events and drafts; pick one to manage it |
| `/my-events` | Events you're signed up for (everyone) |
| `/event-scheduled` | Upcoming dates and post times, including future repeats |
| `/event-settings` | Timezone, manager roles, event channels, templates, auto-delete, **Event history** and **Export signups** |

## Using it

### Making an event
1. Run `/event-create` and type a name. A private panel opens.
2. Press **Edit** next to each section:
    - **Time:** date, repeat days, start and end (24-hour clock), and when to post (e.g. `1D1H15M` before).
    - **Signup options:** slots, limits, role locks and caps.
    - **Channel & mentions:** channel, roles to ping, who can sign up, and the Sign up / Waitlist / Calendar toggles.
    - **Reminders:** when the reminder goes out and who it pings.
    - **Title:** name, description and info lines.
3. Press **Publish now**, or **Schedule post** if you set a post time.

- **One-time event:** type the date (`2026-12-15`, `15 Dec`, `sat`, `tomorrow`) and tick no days.
- **Repeating event:** tick the days. The date is optional; if given, the first event is the first ticked day on or after it.
- **Save** keeps a draft to finish later. **Close** without saving deletes a new event.

### Editing and saving
Open an event with ⚙️ **Manage** on its post, or with `/events`. You edit an unsaved copy: the post, the schedule and other events don't change until you press **Save**. Save shows every change as before → after. For a repeating event it also asks where to apply them:

| Choice | What changes |
|---|---|
| This event only | Only this date. New repeats keep the previous setup |
| This and future events | This date, later dates already posted or scheduled, and every new repeat |
| All events in the series | Every upcoming date already posted or scheduled, and every new repeat |

- Other dates keep their own day; a new start/end time is applied as the same time of day.
- Slots are matched by name, so signups stay with their slot. Removing a slot drops its signups (the summary warns you).
- Repeat settings (**More → Edit Series**) only save with *This and future* or *All*; Save picks *This and future* for you.
- If the time changed and people are signed up, **Save & notify signups** pings them.
- **Close** (it asks first), or letting the panel expire after about 14 minutes, throws unsaved changes away.

**Buttons under the panel:** *Attendees · Save · Close · More* (drafts: *Publish · Save · Close · More*). **More** holds:

- **Edit Series:** how often it repeats, days, last date, and cancel one upcoming date.
- **Cancel Event:** cancels only this date. The post is marked cancelled and a series carries on. **Reopen Event** undoes it.
- **Delete Event**, **Repost**, **Save Template**, **Clone Event**. Delete Event and Repost (and moving a post to another channel) also remove the old reminder thread.

These actions happen right away. Opening a new panel or list removes your previous one.

### Waitlist
- Each slot has its own queue. When a spot opens, the person who joined the queue first gets it.
- Spots open when someone leaves or switches, when a manager removes or moves someone, or when a saved change raises the limit.
- Leaving and rejoining puts you at the back. Queue order survives restarts.
- **Role caps still apply.** If the person at the front is blocked by a cap, the queue waits. Nobody behind them, and no new signup, can take the spot. If that person leaves, the next in line is checked immediately.
- Members who already have a spot are asked before switching to a full slot.
- Manager additions under **Attendees** are manual overrides and are recorded in the history.

### Templates
- The slot layouts offered in `/event-create` come from **`templates.json`** if it exists, otherwise from the bundled **`templates.default.json`**. That file holds two samples: `event` (Going / Maybe / Late) and `raid` (Tank 2, Healer 4, Damage 14, with a waitlist).
- To use your own, copy `templates.default.json` to `templates.json` and edit it. `templates.json` is git-ignored, so your server's templates stay out of the repo.
- Managers can also make templates in `/event-settings` → **🆕 New Template**, or with **More → Save Template** on any event. Those are stored per server in `events.db`.
- The template marked `"default": true` is used when `/event-create` is run without one; otherwise the first template is used.
- Template keys:
    - `slots`: each with `name`, `emoji`, `max` (0 = unlimited), and optional `roles` and `role_limits`
    - other keys: `waitlist`, `reminder` (minutes), `description`, `info`, `announcement` (no signup buttons), `ping_roles`, `open_to`, `remind_target`, `color`, `image_url`, `attendee_role`
- Role names are matched to your server's roles by name.

### Settings (`/event-settings`)
- **Manager roles, timezone and event channels.** With event channels set, `/event-create` only works in those channels. Changes apply when you press **Save**.
- **Edit a template…** and **🆕 New Template**.
- **Auto-delete:**
    - It's a server-wide rule that removes old event posts, their threads and calendar entries.
    - There are separate timers for events with no end time (counted from the start, `2h` by default) and with an end time (counted from the end). Each accepts values like `30m`, `2h`, `1d1h15m` or `off`.
    - The event record, signups and history are kept.
    - It needs Manage Threads and Manage Events.
- **Event history** and **Export signups** (see below). Lists page with the blue **◀ Previous** / **Next ▶** buttons.

### History and exports
Both open from `/event-settings`.

- **History** logs every manager change: who made it, when, and before → after. That includes changes to settings, slots, attendees, cancellations, clones and automatic changes. Members joining or leaving aren't logged. **Export history** downloads it as CSV.
- **Export signups** asks for an event ID: leave it blank for every event, or enter one event's number. Exports contain only the people confirmed **when each event started**; later changes don't alter them.
    - Columns: `event_id`, `event_name`, `event_start`, `timezone`, `member_id`, `member_name`, `slot`.
    - Each repeat has its own roster, and large files are zipped automatically.

### Emoji in slots
Slot emoji fields accept the emoji itself (`🚩`), standard shortcuts (`:thumbsup:`), this server's custom emoji names (`:myemoji:`), or full codes (`<:myemoji:1234567890>`).

## Project layout

| Path | What it is |
|---|---|
| `bot.py` | Starts the bot and runs the 30-second background loop |
| `eventbot/config.py` | `.env` settings and constants |
| `eventbot/database.py` | Database tables, upgrades, templates file |
| `eventbot/parsing.py` | Times, durations, emoji, role lists |
| `eventbot/schedule.py` | Repeat schedules, post times, auto-delete times |
| `eventbot/staging.py` | Unsaved edits and Save (this / future / all) |
| `eventbot/signups.py` | Join, leave, waitlist, promotion |
| `eventbot/client.py` | Discord client, manager permissions, error replies |
| `eventbot/ui.py` | Forms, buttons, Close and message clean-up helpers |
| `eventbot/render.py` | The public event post |
| `eventbot/buttons.py` | Slot and Manage buttons on the post |
| `eventbot/actions.py` | Posting, refreshing, reminders, threads, repeats, cleanup |
| `eventbot/panel.py`, `eventbot/panel_*.py` | The manager panel and its pages |
| `eventbot/history.py` | Event history and signup export |
| `eventbot/schedule_view.py`, `settings_panel.py`, `commands.py` | `/event-scheduled`, `/event-settings`, slash commands |
| `eventbot/audit.py`, `eventbot/rosters.py` | History and start-roster storage |
| `templates.default.json` | Sample templates (`event`, `raid`) |
| `.env.example` | Settings template |
| `tests/` | Offline tests (no Discord connection) |

## Data and hosting
- All data lives in `events.db` (SQLite) next to `bot.py`. It is created on first start and upgrades itself. Back it up.
- Run only one copy of the bot per database.
- The bot must stay running for reminders, scheduled posts, repeats and auto-delete.
- A small deployment serving one or a few servers fits comfortably in 1 GB RAM. A test database with 1,000 events (50 members each), their rosters and 14,000 history entries used about 23 MB.

## Tests

```bash
python -m unittest discover -s tests
```

The tests use the real database schema with Discord mocked; they don't connect to Discord.
