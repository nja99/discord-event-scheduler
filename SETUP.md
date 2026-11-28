# Event Signup Bot: Setup Guide

A Discord bot for event signups, with role-locked slots, waitlists, repeating events and reminders. Everything is managed with buttons and forms inside Discord. This guide covers running it on your own computer or any server (a VPS, a Raspberry Pi, a home PC).

## What you need

- **Python 3.10 or newer** ([python.org/downloads](https://www.python.org/downloads/)). Check with `python --version` (or `python3 --version`).
- A Discord account with permission to add bots to your server.
- A computer that stays on while the bot should run. Reminders, scheduled posts and repeats only happen while it's running.

## 1. Create the Discord bot

1. Open the [Discord Developer Portal](https://discord.com/developers/applications) → **New Application**, and give it a name.
2. Go to **Bot** → **Reset Token**, and copy the token. Treat it like a password: never share it or commit it to GitHub.
3. Go to **OAuth2 → URL Generator**:
    - **Scopes:** `bot` and `applications.commands`
    - **Bot permissions:** View Channels, Send Messages, Embed Links, Read Message History, Mention Everyone, Create Public Threads, Send Messages in Threads, Manage Threads, Manage Roles and Manage Events
4. Open the generated link and add the bot to your server.

No privileged intents are needed.

## 2. Download and install

```bash
git clone https://github.com/<you>/<repo>.git event-bot
cd event-bot
python -m venv .venv
```

Activate the virtual environment:

| System | Command |
| --- | --- |
| Windows | `.venv\Scripts\activate` |
| macOS / Linux | `source .venv/bin/activate` |

Then install the requirements:

```bash
pip install -r requirements.txt
```

You can also download the repository as a ZIP from GitHub (Code → Download ZIP) and extract it instead of using `git clone`.

## 3. Configure

Copy `.env.example` to `.env` and fill it in:

```ini
DISCORD_TOKEN=your-bot-token
DEFAULT_TIMEZONE=GMT+8
DEV_GUILD_ID=your-server-id
```

| Setting | Required | What it does |
| --- | --- | --- |
| `DISCORD_TOKEN` | Yes | The bot token from step 1 |
| `DEFAULT_TIMEZONE` | No | Starting timezone, as a city (`Europe/London`) or offset (`GMT+8`). Default `UTC`. Each server can change it in `/event-settings` |
| `DEV_GUILD_ID` | No | Your server ID. Commands appear instantly there instead of after up to an hour. Right-click the server icon (Developer Mode on) → Copy Server ID |
| `DB_PATH` | No | Where the database lives. Default `events.db` next to `bot.py` |
| `TEMPLATES_PATH` | No | Your templates file. Default `templates.json` next to `bot.py`; if it doesn't exist, `templates.default.json` is used |
| `EMBED_COLOR` | No | Default post color as hex, e.g. `F1C40F` |

**Templates:** the bot uses `templates.json` if it exists, otherwise the bundled `templates.default.json` (two samples, `event` and `raid`). To make your own, copy `templates.default.json` to `templates.json` and edit it; `templates.json` is git-ignored. Managers can also make templates in `/event-settings`. The console says which file was loaded.

## 4. Run it

```bash
python bot.py
```

The bot is ready when the console shows `Logged in as …`. In Discord:

1. Run `/event-settings` to set the timezone, manager roles and event channels, then press **Save**.
2. Run `/event-create` in the channel where the event should be posted.

Stop the bot with `Ctrl+C`.

## 5. Keep it running

The bot has to keep running for reminders and scheduled posts to happen. Pick one option:

**Linux server (systemd)**: create `/etc/systemd/system/event-bot.service`:

```ini
[Unit]
Description=Event Signup Bot
After=network-online.target

[Service]
WorkingDirectory=/home/youruser/event-bot
ExecStart=/home/youruser/event-bot/.venv/bin/python bot.py
Restart=always
User=youruser

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now event-bot
journalctl -u event-bot -f      # view the log
```

**Quick and simple (any system):** run it inside `tmux` or `screen` on Linux/macOS, or leave the terminal window open on Windows.

**Bot hosting panels** (Pterodactyl-based hosts and similar): upload the files, set the startup file to `bot.py` and the requirements file to `requirements.txt`, and add the `.env` file.

Run only **one** copy of the bot against the same database.

## 6. Updating

1. Stop the bot.
2. Back up `events.db`.
3. Run `git pull` (or replace `bot.py` and the `eventbot/` folder).
4. Run `pip install -r requirements.txt`.
5. Start the bot again.

Keep `.env`, `events.db` and `templates.json`. The database upgrades itself.

## Commands

| Command | Who | What it does |
| --- | --- | --- |
| `/event-create` | Managers | Name a new event (optionally from a template), then set it up in a panel |
| `/events` | Managers | Upcoming events and drafts; pick one to manage it |
| `/my-events` | Everyone | Events you're signed up for |
| `/event-scheduled` | Managers | Upcoming dates and post times, including future repeats |
| `/event-settings` | Managers | Timezone, manager roles, event channels, templates, auto-delete, event history and signup exports |

**Managers** are the server owner, anyone with Administrator, Manage Server or Manage Events, and any role added in `/event-settings`. Everyone else signs up with the buttons on the event post.

## Features

- **Panels with Save / Close:** every change waits for 💾 Save; ✖️ Close throws it away (and asks first).
- **Slots:** each with an emoji, a limit, optional role locks and per-role caps.
- **Waitlist:** full slots queue people first come, first served, and promote them automatically with a DM.
- **Repeats:** weekly on chosen days, every 2 weeks or monthly. Each date is its own post, posted a set time before it starts. For a repeating event, Save asks whether changes apply to this event only, this and future events, or all events in the series.
- **Reminders:** in a thread under the post, pinging signups, roles, @here or @everyone.
- **Timezones:** times show in each person's own timezone.
- **Announcements:** posts without signup buttons.
- **Templates, history, CSV exports and auto-delete** of old posts.

See `README.md` for full details.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `Set DISCORD_TOKEN` / `Improper token` | `.env` is missing, misnamed (it must be exactly `.env`) or has the wrong token |
| `No module named …` | Activate the virtual environment and run `pip install -r requirements.txt` |
| Commands don't appear | Set `DEV_GUILD_ID` and restart, or wait up to an hour for global commands |
| "Only event managers can do this" | Add your role in `/event-settings` |
| "I can't post in #channel" | Give the bot View Channel, Send Messages and Embed Links there |
| Times are off by some hours | Fix the timezone in `/event-settings`, then re-enter the time |
| Attendee role isn't given | The bot needs Manage Roles, and its role must be above the attendee role |

## Running the tests

```bash
python -m unittest discover -s tests
```

The tests use a temporary database and don't connect to Discord.
