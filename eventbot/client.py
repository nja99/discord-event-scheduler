"""The Discord client, manager permissions, error replies and self-dismissing messages."""
from __future__ import annotations

from .signups import *  # noqa: F401,F403

# =========================================================================== #
# Permissions + errors
# =========================================================================== #
def is_manager(member) -> bool:
    if not isinstance(member, discord.Member):
        return False
    p = member.guild_permissions
    if p.administrator or p.manage_guild or p.manage_events:
        return True
    roles = set(db.manager_roles(member.guild.id))
    return any(r.id in roles for r in member.roles)


NOT_MANAGER = "⛔ Only event managers can do this. (Admins can add manager roles in `/event-settings`.)"
MANAGER_PERMS = "Administrator, Manage Server or Manage Events"


def manager_roles_by_permission(guild: discord.Guild) -> list[discord.Role]:
    """Roles whose Discord permissions make their members event managers."""
    return [r for r in guild.roles if not r.is_default() and not r.managed and
            (r.permissions.administrator or r.permissions.manage_guild or r.permissions.manage_events)]


def who_can_manage(guild: discord.Guild) -> str:
    picked = db.manager_roles(guild.id)
    by_perm = [r for r in manager_roles_by_permission(guild) if r.id not in picked]
    lines = [f"**Picked in settings:** {role_mentions(picked) if picked else 'none'}",
             f"**By Discord permission** ({MANAGER_PERMS}): "
             f"{' '.join(r.mention for r in reversed(by_perm)) if by_perm else 'none'}"]
    if guild.owner_id:
        lines.append(f"**Server owner:** <@{guild.owner_id}>")
    return "\n".join(lines)


def not_manager_msg(guild: Optional[discord.Guild]) -> str:
    if not guild:
        return NOT_MANAGER
    return "⛔ Only event managers can do this.\n" + who_can_manage(guild)


DISMISS_INFO = 12      # seconds before a private info/success note disappears
DISMISS_SIGNUP = 8     # signup confirmations
DISMISS_ERROR = 20     # errors stay a bit longer
DISMISS_CLOSED = 5     # a panel after Save / Discard / Delete
DISMISS_PUBLISHED = 8  # a panel after Publish / Post now (time to click the link)
DISMISS_LIST = 120     # /events and /my-events


async def _delete_later(inter: discord.Interaction, delay: float, message=None):
    """Remove a private message after `delay` seconds (interaction tokens allow this for 15 minutes)."""
    await asyncio.sleep(delay)
    try:
        if message is not None:
            await message.delete()
        else:
            await inter.delete_original_response()
    except (discord.HTTPException, AttributeError):
        pass


def dismiss_later(inter: discord.Interaction, delay: float, message=None):
    asyncio.get_running_loop().create_task(_delete_later(inter, delay, message))


async def send_ephemeral(inter: discord.Interaction, msg: str, *, delete_after: Optional[float] = DISMISS_INFO, **kw):
    """Private reply that removes itself after `delete_after` seconds (None = keep, e.g. when it has buttons)."""
    kw.setdefault("allowed_mentions", discord.AllowedMentions.none())
    if "view" in kw:
        delete_after = None
    if inter.response.is_done():
        m = await inter.followup.send(msg, ephemeral=True, wait=True, **kw)
        if delete_after:
            dismiss_later(inter, delete_after, m)
    else:
        await inter.response.send_message(msg, ephemeral=True, **kw)
        if delete_after:
            dismiss_later(inter, delete_after)


async def report_error(inter: discord.Interaction, error: Exception):
    original = getattr(error, "original", error)
    if isinstance(original, UserError):
        msg = f"⚠️ {original}"
    elif isinstance(original, app_commands.CheckFailure):
        msg = NOT_MANAGER
    else:
        log.exception("Unhandled error", exc_info=original)
        msg = f"Something went wrong: `{type(original).__name__}: {original}`"
    try:
        await send_ephemeral(inter, msg, delete_after=DISMISS_ERROR)
    except discord.HTTPException:
        pass




class EventBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default())
        self.persistent_items: list = []   # buttons that keep working after a restart (added by buttons.py)
        self.background_tasks: list = []   # loops started once connected (added by bot.py)

    async def setup_hook(self):
        self.add_dynamic_items(*self.persistent_items)
        self.tree.on_error = report_error
        if DEV_GUILD_ID:
            g = discord.Object(id=int(DEV_GUILD_ID))
            self.tree.copy_global_to(guild=g)
            await self.tree.sync(guild=g)
            log.info("Commands synced to dev guild %s", DEV_GUILD_ID)
        else:
            await self.tree.sync()
            log.info("Commands synced globally (can take a few minutes to appear)")
        for task in self.background_tasks:
            task.start()

    async def on_ready(self):
        log.info("Logged in as %s (%s)", self.user, self.user.id)


bot = EventBot()


def jump_url(ev) -> Optional[str]:
    if not ev["message_id"]:
        return None
    return f"https://discord.com/channels/{ev['guild_id']}/{ev['channel_id']}/{ev['message_id']}"


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
