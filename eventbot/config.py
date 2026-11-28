"""Settings from .env, logging, shared imports and constants."""
from __future__ import annotations

import asyncio
import calendar
import csv
import io
import json
import logging
import os
import re
import sqlite3
import time
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import discord
import emoji as emoji_lib
from discord import app_commands
from discord.ext import commands, tasks

from .audit import audit_actor, install_audit, read_history, record_audit, register_audit_functions, without_audit
from .rosters import capture_started_rosters, install_rosters, read_start_rosters, register_roster_functions

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    load_dotenv()
except ImportError:
    pass

# =========================================================================== #
# Config
# =========================================================================== #
BASE = Path(__file__).resolve().parent.parent  # the folder with bot.py, .env and events.db
TOKEN = os.getenv("DISCORD_TOKEN")
DB_PATH = os.getenv("DB_PATH", str(BASE / "events.db"))
TEMPLATES_PATH = os.getenv("TEMPLATES_PATH", str(BASE / "templates.json"))
DEFAULT_TZ = os.getenv("DEFAULT_TIMEZONE", "UTC")
DEV_GUILD_ID = os.getenv("DEV_GUILD_ID")
EMBED_COLOR = int(os.getenv("EMBED_COLOR", "F1C40F"), 16)
PANEL_COLOR = 0x5865F2
MAX_SLOTS = 20          # 20 slot buttons + Cancel + Manage <= 25 components
PANEL_TIMEOUT = 840     # interaction tokens last 15 min

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("eventbot")


class UserError(Exception):
    """Shown to the user as-is."""


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
