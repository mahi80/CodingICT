"""Who decides a case that is waiting for a person: three levels, and how a case moves between them.

    Level 1  a coder         any ordinary queue ("general", a specialty's queue)
    Level 2  a team lead     the queue "supervisor"
    Level 3  a physician     the queue "physician"

The AI is not on this ladder. It finalises what the rules let it finalise and stops for everything else; from there
on only people decide, and no level's decision is ever made for it.

How a case moves:

- It starts at level 1, or higher when a customer convention names the queue of a higher level for it.
- Anyone working it may pass it up one level, never two, and must say why: the next person reads that first.
- A team lead or a physician may send it back down with a note.
- A coder works level 1. A team lead works levels 1 and 2. A physician works level 3 only, and only answers: the
  case goes back to the team lead with the answer, and the codes stay with the coding team.
- Whoever passed a case up does not decide it at the level it went to: passing up asks for a second person.

A level is a queue name, so nothing about a waiting case had to change shape to carry it: the queue of level 2 has
been called "supervisor" since escalation was first built, and cases escalated before this module existed are at
level 2 as they stand.
"""
from __future__ import annotations

class Refused(Exception):
    """This person may not take this action on this case as it waits now. The message is for them."""


TEAM_LEAD_QUEUE = "supervisor"
PHYSICIAN_QUEUE = "physician"
DEFAULT_QUEUE = "general"
NAMES = {1: "coder", 2: "team lead", 3: "physician"}
_LEVEL = {TEAM_LEAD_QUEUE: 2, PHYSICIAN_QUEUE: 3}
_QUEUE = {2: TEAM_LEAD_QUEUE, 3: PHYSICIAN_QUEUE}
TOP = max(NAMES)

DECIDE = ("approve", "edit", "reject")      # what ends the wait: the claim is finalised, or a query goes to the provider
MOVE = ("escalate", "return")               # what keeps it waiting, at another level or in another queue
NOTE_MIN = 3

# Which levels a role works. A platform admin who may also code (users.admins_can_code, for small teams) works
# levels 1 and 2. Nobody answers as a physician without holding the physician's role.
_ROLE_LEVELS = {"coder": {1}, "supervisor": {1, 2}, "physician": {3}}


def level_of_queue(queue: str | None) -> int:
    return _LEVEL.get(str(queue or ""), 1)


def queue_of_level(level: int, home: str | None = None) -> str:
    return _QUEUE.get(level) or home or DEFAULT_QUEUE


def queue_above(queue: str | None) -> str | None:
    level = level_of_queue(queue)
    return _QUEUE.get(level + 1)


def queue_below(queue: str | None, home: str | None) -> str | None:
    level = level_of_queue(queue)
    return None if level <= 1 else queue_of_level(level - 1, home)


def home_of(queue: str | None, home: str | None = None) -> str:
    """The level-1 queue a case belongs to. A case that started at a higher level, or was passed up before the
    home queue was kept, goes back to the general queue."""
    if home and level_of_queue(home) == 1:
        return home
    return queue if queue and level_of_queue(queue) == 1 else DEFAULT_QUEUE


def highest(queues: list[str | None]) -> str | None:
    """Of several queues named for one case, the one of the highest level; the first named among equals."""
    named = [q for q in queues if q]
    return max(named, key=level_of_queue) if named else None


def levels_of_role(role: str | None, admins_code: bool = True) -> frozenset[int]:
    if role == "platform_admin" and admins_code:
        return frozenset({1, 2})
    return frozenset(_ROLE_LEVELS.get(role or "", ()))


def destination(queue: str | None, home: str | None, action: str, to_queue: str | None = None) -> str:
    """Where a move takes a case. Raises ValueError, in words for the person, when the move is not one the ladder has."""
    here = level_of_queue(queue)
    if action == "return":
        if here <= 1:
            raise ValueError("this case is at the first level: there is no level to send it back to")
        return queue_of_level(here - 1, home_of(queue, home))
    if action != "escalate":
        raise ValueError(f"{action} does not move a case")
    up = queue_above(queue)
    if to_queue is None or to_queue == up:
        if up is None:
            raise ValueError("there is no level above the physician: send the case back with your answer")
        return up
    there = level_of_queue(to_queue)
    if here == 1 and there == 1:
        if to_queue == (queue or DEFAULT_QUEUE):
            raise ValueError(f"this case is already in the queue '{to_queue}'")
        return to_queue                       # sideways, to another team's queue at the same level
    if there > here:
        raise ValueError(f"a case goes up one level at a time: from here it goes to a {NAMES[here + 1]}")
    raise ValueError("to send a case to a lower level, send it back (action 'return')")


def needs_note(queue: str | None, action: str, to_queue: str) -> str | None:
    """What a move must come with, as a sentence for the person, or None when a note is optional."""
    if action == "return":
        return ("write your answer: the team lead reads it before deciding" if level_of_queue(queue) == TOP
                else "say why you are sending it back: the next person reads this first")
    if level_of_queue(to_queue) > level_of_queue(queue):
        return f"say why this needs a {NAMES[level_of_queue(to_queue)]}: they read this first"
    return None


def passed_up_by(queue: str | None, passed: list[dict] | None) -> str | None:
    """Who passed the case up to the level it is at now, when passing up is the move that brought it here. The last
    move is the one that put the case where it is: after it was sent back down, nobody's pass-up stands."""
    last = passed[-1] if passed else None
    if not last or last.get("to") != queue or last.get("action") != "escalate":
        return None
    if level_of_queue(last.get("to")) <= level_of_queue(last.get("from")):
        return None                           # sideways, to another queue of the same level
    return str(last.get("by") or "").lower() or None


def refusal(role: str | None, admins_code: bool, queue: str | None, action: str, passed: list[dict] | None = None,
            who: str | None = None) -> str | None:
    """Why this person may not take this action on a case in this queue, or None when they may."""
    here = level_of_queue(queue)
    mine = levels_of_role(role, admins_code)
    if not mine:
        return f"the role {role or 'none'} does not decide cases in the review queue"
    if here not in mine:
        if here == TOP:
            return "this case is with a physician: it comes back with the physician's answer"
        if mine == {TOP}:
            return "this case has not been passed to a physician"
        return f"this case is with a {NAMES[here]} (level {here}); a {NAMES[max(mine)]} cannot decide it"
    if here == TOP and action != "return":
        return ("a physician answers the question and sends the case back (action 'return'); the codes stay with the "
                "coding team")
    if action in DECIDE and who and passed_up_by(queue, passed) == who.lower():
        return "you passed this case up yourself: another person at this level decides it"
    return None
