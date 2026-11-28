"""Join, leave, waitlist and promotion."""
from __future__ import annotations

from .staging import *  # noqa: F401,F403

# =========================================================================== #
# Signup logic (join / leave / waitlist / promotion)
# =========================================================================== #
_locks: dict[int, asyncio.Lock] = {}


def lock_for(eid: int) -> asyncio.Lock:
    return _locks.setdefault(eid, asyncio.Lock())


def fit_problem(slot, counted_roles, exclude_uid=None) -> Optional[str]:
    """None if a person (counting toward `counted_roles`) fits into the slot."""
    conf = [o for o in db.confirmed(slot["id"]) if o["user_id"] != exclude_uid]
    if slot["max"] and len(conf) >= slot["max"]:
        return f"**{slot['name']}** is full ({len(conf)}/{slot['max']})"
    limits = load_limits(slot)
    for r in counted_roles:
        if r in limits:
            used = sum(r in json.loads(o["roles"]) for o in conf)
            if used >= limits[r]:
                return f"**{slot['name']}** already has the max of <@&{r}> ({used}/{limits[r]})"
    return None


def promote(eid: int, sid: int) -> list[tuple[int, str]]:
    """Move people from the waitlist into free spots. Returns [(user_id, slot_name)]."""
    slot = db.slot(sid)
    if not slot or slot["event_id"] != eid:
        return []
    out = []
    for w in db.waitlist(sid):
        if fit_problem(slot, json.loads(w["roles"])) is not None:
            break  # strict FCFS: a blocked first person must not be overtaken
        db.run("UPDATE signups SET waitlisted=0, joined_at=? WHERE event_id=? AND user_id=?", time.time(), eid, w["user_id"])
        out.append((w["user_id"], slot["name"]))
    return out


def promote_all(eid: int) -> list[tuple[int, str]]:
    out = []
    for s in db.slots(eid):
        out += promote(eid, s["id"])
    return out


def add_members_to_slot(eid: int, sid: int, members) -> tuple[list, list[tuple[int, str]]]:
    """Manager adds/moves. Fill any vacancies after the entire batch has been moved."""
    slot = db.slot(sid)
    if not slot or slot["event_id"] != eid:
        raise UserError("That slot no longer exists in this event.")
    limits = load_limits(slot)
    added, affected = [], set()
    for member in members:
        if getattr(member, "bot", False):
            continue
        current = db.signup(eid, member.id)
        if current:
            affected.add(current["slot_id"])
        db.put_signup(eid, member.id, sid, member.display_name,
                      [role_id for role_id in limits if role_id in member_role_ids(member)])
        added.append(member)
    promoted = []
    for old_sid in sorted(affected):
        promoted.extend(promote(eid, old_sid))
    return added, promoted


@dataclass
class JoinResult:
    msg: str
    changed: bool = False
    promoted: list = field(default_factory=list)
    confirm: bool = False


def do_join(ev, slot, member, force_waitlist=False) -> JoinResult:
    eid = ev["id"]
    roles = member_role_ids(member)
    current = db.signup(eid, member.id)

    if current and current["slot_id"] == slot["id"]:  # clicking your own slot = leave it
        db.remove_signup(eid, member.id)
        if current["waitlisted"]:
            return JoinResult(f"👋 You left the **{slot['name']}** waitlist.", True, promote(eid, slot["id"]))
        return JoinResult(f"👋 Removed you from **{slot['name']}**.", True, promote(eid, slot["id"]))

    open_to = json.loads(ev["allowed_roles"])
    if open_to and not roles & set(open_to):
        return JoinResult(f"🔒 This event is only open to {role_mentions(open_to)}.")
    req = json.loads(slot["roles"])
    if req and not roles & set(req):
        return JoinResult(f"🔒 **{slot['name']}** is only for {role_mentions(req)}.")

    counted = [r for r in load_limits(slot) if r in roles]
    promoted = promote(eid, slot["id"])
    problem = fit_problem(slot, counted)
    if problem is None and db.waitlist(slot["id"]):
        problem = f"**{slot['name']}** has people waiting ahead of you"
    frees_old = current is not None and not current["waitlisted"]
    old = db.slot(current["slot_id"]) if current else None

    if problem is None:
        db.put_signup(eid, member.id, slot["id"], member.display_name, counted)
        promoted += promote(eid, current["slot_id"]) if current else []
        moved = f" (moved from {old['name']})" if old else ""
        return JoinResult(f"✅ You're signed up as **{slot['name']}**{moved}.\n"
                          f"-# To cancel, click **{slot['name']}** again.", True, promoted)

    if not ev["waitlist"]:
        return JoinResult(f"⛔ {problem}.", bool(promoted), promoted)
    if frees_old and not force_waitlist:
        return JoinResult(f"{problem}. Join its waitlist? You'd give up your **{old['name']}** spot.",
                          bool(promoted), promoted, confirm=True)
    db.put_signup(eid, member.id, slot["id"], member.display_name, counted, waitlisted=True)
    promoted += promote(eid, current["slot_id"]) if current else []
    pos = [w["user_id"] for w in db.waitlist(slot["id"])].index(member.id) + 1
    return JoinResult(f"⏳ {problem}, so you're **#{pos}** on the waitlist. "
                      f"You'll get a DM if a spot opens.\n-# To leave the waitlist, click **{slot['name']}** again.",
                      True, promoted)


def do_leave(ev, member) -> JoinResult:
    current = db.signup(ev["id"], member.id)
    if not current:
        return JoinResult("You're not signed up for this event.")
    db.remove_signup(ev["id"], member.id)
    promoted = promote(ev["id"], current["slot_id"])
    return JoinResult(f"👋 Your signup for **{ev['title']}** was cancelled.", True, promoted)


__all__ = [name for name in dir() if not name.startswith("__")]  # pass everything on to later modules
