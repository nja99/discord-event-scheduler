"""Generic UI pieces: forms (modals), buttons and audited callbacks."""
from __future__ import annotations

from .client import *  # noqa: F401,F403

# =========================================================================== #
# Generic UI helpers
# =========================================================================== #
Callback = Callable[[discord.Interaction], Awaitable[None]]


def audited_callback(callback):
    """Attribute database changes to the manager for the full asynchronous action."""
    if getattr(callback, "_event_audited", False):
        return callback

    async def run(inter):
        with audit_actor(inter.user.id, inter.user.display_name):
            return await callback(inter)
    run._event_audited = True
    return run


class FormModal(discord.ui.Modal):
    """A modal built from a list of fields; calls on_submit(inter, values_dict)."""

    def __init__(self, title: str, fields: list[dict], on_submit):
        super().__init__(title=title[:45], timeout=600)
        self._cb = on_submit
        self._inputs: dict[str, discord.ui.Item] = {}
        for f in fields:
            if f.get("kind") == "select":
                req = f.get("required", False)  # optional dropdowns show no * in Discord
                comp = discord.ui.Select(min_values=1 if req else 0, max_values=1, required=req, options=[
                    discord.SelectOption(label=lbl[:100], value=val, description=(desc or None) and desc[:100],
                                         default=val == f.get("default")) for val, lbl, desc in f["options"]][:25])
            elif f.get("kind") == "days":
                comp = discord.ui.CheckboxGroup(
                    required=False, min_values=0, max_values=7,
                    options=[discord.CheckboxGroupOption(label=DAY_FULL[i], value=str(i), default=i in (f.get("default") or []))
                             for i in range(7)])
            else:
                comp = discord.ui.TextInput(
                    default=(f.get("default") or None), placeholder=f.get("placeholder"),
                    required=f.get("required", False), max_length=f.get("max", 100),
                    style=discord.TextStyle.paragraph if f.get("long") else discord.TextStyle.short)
            self._inputs[f["key"]] = comp
            self.add_item(discord.ui.Label(text=f["label"][:45], description=(f.get("hint") or None) and f["hint"][:100],
                                           component=comp))

    async def on_submit(self, inter: discord.Interaction):
        if not is_manager(inter.user):
            return await send_ephemeral(inter, not_manager_msg(inter.guild))
        def read(v):
            if isinstance(v, discord.ui.CheckboxGroup):
                return [int(x) for x in v.values]
            if isinstance(v, discord.ui.Select):
                return v.values[0] if v.values else ""
            return v.value.strip()
        values = {k: read(v) for k, v in self._inputs.items()}
        with audit_actor(inter.user.id, inter.user.display_name):
            await self._cb(inter, values)

    async def on_error(self, inter: discord.Interaction, error: Exception):
        await report_error(inter, error)


def button(view, label, cb: Callback, *, style=discord.ButtonStyle.secondary, emoji=None, row=None, disabled=False):
    b = discord.ui.Button(label=label[:80], style=style, emoji=emoji, row=row, disabled=disabled)
    b.callback = audited_callback(cb)
    view.add_item(b)
    return b


CLOSE_EMOJI = "✖️"  # every Close button


async def close_message(inter: discord.Interaction):
    """Dismiss the message this button sits on."""
    if not inter.response.is_done():
        await inter.response.defer()
    try:
        await inter.delete_original_response()
    except discord.HTTPException:
        pass


# Each person's latest private bot message (panel, list, settings…). Opening a new one removes the old one.
_last_message: dict[int, Callable[[], Awaitable[None]]] = {}


def remember_message(user_id: int, remove: Callable[[], Awaitable[None]]):
    _last_message[user_id] = remove


async def dismiss_previous(user_id: int):
    remove = _last_message.pop(user_id, None)
    if remove:
        try:
            await remove()
        except discord.HTTPException:
            pass  # already gone, or its token expired


def remover(inter: discord.Interaction, view=None):
    """Removes the private message this interaction sent (and stops its buttons)."""
    async def remove():
        if view is not None:
            view.stop()
        await inter.delete_original_response()
    return remove


async def replace_message(inter: discord.Interaction, **kw):
    """Open a new private message in place of the one that was clicked: send the new one, remove the old one.
    Returns the new message."""
    if not inter.response.is_done():
        await inter.response.defer()
    msg = await inter.followup.send(ephemeral=True, wait=True, **kw)
    try:
        await inter.delete_original_response()
    except discord.HTTPException:
        pass
    return msg


def close_button(view, *, row=None, label="Close"):
    """The red Close button every bot message gets: it removes the message."""
    async def close(inter):
        view.stop()
        await close_message(inter)
    b = discord.ui.Button(label=label, emoji=CLOSE_EMOJI, style=discord.ButtonStyle.danger, row=row)
    b.callback = close
    view.add_item(b)
    return b


def close_view() -> discord.ui.View:
    """A view with only a Close button, for plain messages (lists, exports)."""
    view = discord.ui.View(timeout=PANEL_TIMEOUT)
    close_button(view)
    return view


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
